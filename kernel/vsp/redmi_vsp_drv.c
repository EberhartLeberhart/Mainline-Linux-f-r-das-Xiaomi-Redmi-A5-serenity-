// SPDX-License-Identifier: GPL-2.0
/*
 * redmi_vsp_drv: Treiber fuer den Video-Decoder (VSP) des UMS9230 (Redmi A5).
 *
 * Etappe 3a: Strom ueber Runtime-PM (Stromdomaene ap_vsp), Takte, IOMMU.
 * Etappe 3b: Reset (VSP_SOFT_RST + VSP_GLOBAL_SOFT_RST, nicht der IOMMU-Reset)
 *            und Interrupt SPI 34. Selbsttest beim Laden (Parameter selbsttest).
 * Etappe 3c: Geraetedatei /dev/sprd_vsp mit der Schnittstelle, die Unisocs
 *            Bibliotheken erwarten (ioctl-Magie 'm', Nummern 1-18, mmap der
 *            Register). Neu geschrieben fuer mainline; Nummern und Strukturen
 *            entsprechen Unisocs GPL-Treiber sprd_vsp (sprd_vsp.h).
 *
 * Arbeitsweise wie bei Unisoc: Die Bibliothek bildet die Register per mmap ab
 * und programmiert den VSP selbst. Der Kernel reserviert die Hardware
 * (ACQUAIRE/RELEASE), schaltet Takte (ENABLE/DISABLE), setzt zurueck (RESET),
 * wartet auf den Fertig-Interrupt (COMPLETE) und bildet dma-buf-Puffer ueber
 * die IOMMU ab (GET_IOVA/FREE_IOVA). Der VSP sieht nur Speicher, der ueber
 * GET_IOVA abgebildet wurde.
 */
#include <linux/clk.h>
#include <linux/delay.h>
#include <linux/dma-buf.h>
#include <linux/iosys-map.h>
#include <linux/dma-mapping.h>
#include <linux/fs.h>
#include <linux/interrupt.h>
#include <linux/io.h>
#include <linux/iommu.h>
#include <linux/kthread.h>
#include <linux/ktime.h>
#include <linux/miscdevice.h>
#include <linux/mm.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/pm_runtime.h>
#include <linux/reset.h>
#include <linux/semaphore.h>
#include <linux/slab.h>
#include <linux/uaccess.h>

static bool selbsttest = true;
module_param(selbsttest, bool, 0444);
MODULE_PARM_DESC(selbsttest, "Beim Laden Reset, Interrupt und IOMMU pruefen (Etappe 3a/3b)");

/*
 * Mitschnitt (29.11.): Solange der VSP eingeschaltet ist, liest ein Thread alle ~0,1 ms die IOMMU-
 * (+0x0..0xff), globalen (+0x1000..0x1434) und die bekannten BSM-Register (+0x8000..0x8008, 0x8018,
 * 0x801c) und meldet jede Aenderung mit Zeit seit ENABLE. Die Grenze 0x1434 stammt aus der eigenen
 * Registerausgabe der Bibliothek (print_debug_register_all liest IOMMU 0x0..0xa8 und 0x1000..0x1434),
 * dort liegen auch die Bildparameter (0x1200..) und die Skalierungsmatrix (0x1400..); 30.11. Dazu jedes ioctl. So wird sichtbar, was die
 * Android-Bibliothek einstellt. Nur lesend; weitere BSM-Register werden nicht gelesen, weil ein
 * Lesezugriff dort Daten aus dem Puffer verbrauchen koennte.
 */
static bool mitschnitt;
module_param(mitschnitt, bool, 0644);

/*
 * Schutzzone am oberen Ende des IOMMU-Fensters (0x20000000..0x2fffffff).
 * Die IOVA-Vergabe arbeitet von oben nach unten, die Puffer liegen also direkt
 * unter 0x30000000. Die Bitstrom-Einheit liest bis zur eingestellten Laenge
 * (die Android-Bibliothek nimmt 16 MiB) ueber das Pufferende hinaus voraus;
 * ein Zugriff ausserhalb des Fensters loest einen IOMMU-Fehler aus
 * (+0xac = 1, +0x54 = 0x30000) und die AXI-Anfrage bleibt fuer immer haengen.
 * Gemessen 29.11.2026 mit vsp_forscher.py ueberlauf.
 * Abhilfe: beim Laden wird das oberste Stueck des Fensters mit einer einzigen
 * Nullseite belegt, dann landet jedes Vorauslesen auf dieser Seite.
 */
/*
 * Cache-Abgleich im Treiber (siehe redmi_vsp_sync): seit 01.12. aus. Er glich
 * bei jedem Bild ALLE abgebildeten Puffer ab (bei 1080p ueber 50 MB) und
 * kostete mehr Zeit als das Dekodieren selbst (1080p: 25,5 statt 10,4 ms je
 * Bild). Das Testprogramm gleicht den Strompuffer selbst ab
 * (DMA_BUF_IOCTL_SYNC) und schreibt die Endmarke selbst; ohne Abgleich im
 * Treiber blieben 30/30 Bilder bitgleich. Fuer andere Aufrufer bleibt
 * cache_abgleich=1 als Schalter.
 */
static bool cache_abgleich;
static unsigned int schutz_mib = 32;
module_param(schutz_mib, uint, 0444);
MODULE_PARM_DESC(schutz_mib, "Schutzzone am Fensterende in MiB (0 = aus)");
MODULE_PARM_DESC(mitschnitt, "Registeraenderungen waehrend des Betriebs ins Protokoll (Fehlersuche)");

/* --- Schnittstelle wie Unisocs sprd_vsp.h --- */
#define SPRD_VSP_IOCTL_MAGIC	'm'
#define VSP_CONFIG_FREQ		_IOW(SPRD_VSP_IOCTL_MAGIC, 1, unsigned int)
#define VSP_GET_FREQ		_IOR(SPRD_VSP_IOCTL_MAGIC, 2, unsigned int)
#define VSP_ENABLE		_IO(SPRD_VSP_IOCTL_MAGIC, 3)
#define VSP_DISABLE		_IO(SPRD_VSP_IOCTL_MAGIC, 4)
#define VSP_ACQUAIRE		_IO(SPRD_VSP_IOCTL_MAGIC, 5)
#define VSP_RELEASE		_IO(SPRD_VSP_IOCTL_MAGIC, 6)
#define VSP_COMPLETE		_IO(SPRD_VSP_IOCTL_MAGIC, 7)
#define VSP_RESET		_IO(SPRD_VSP_IOCTL_MAGIC, 8)
#define VSP_HW_INFO		_IO(SPRD_VSP_IOCTL_MAGIC, 9)
#define VSP_VERSION		_IO(SPRD_VSP_IOCTL_MAGIC, 10)
#define VSP_GET_IOVA		_IOWR(SPRD_VSP_IOCTL_MAGIC, 11, struct vsp_iommu_map_data)
#define VSP_FREE_IOVA		_IOW(SPRD_VSP_IOCTL_MAGIC, 12, struct vsp_iommu_map_data)
#define VSP_GET_IOMMU_STATUS	_IO(SPRD_VSP_IOCTL_MAGIC, 13)
#define VSP_SET_CODEC_ID	_IOW(SPRD_VSP_IOCTL_MAGIC, 14, unsigned int)
#define VSP_GET_CODEC_COUNTER	_IOWR(SPRD_VSP_IOCTL_MAGIC, 15, unsigned int)
#define VSP_SET_SCENE		_IO(SPRD_VSP_IOCTL_MAGIC, 16)
#define VSP_GET_SCENE		_IO(SPRD_VSP_IOCTL_MAGIC, 17)
#define VSP_SYNC_GSP		_IO(SPRD_VSP_IOCTL_MAGIC, 18)

struct vsp_iommu_map_data {
	int fd;
	uint64_t size;
	uint64_t iova_addr;
	uint8_t need_cache_sync;
};

#define SPRD_VSP_MAP_SIZE	0x14000	/* so gross darf die Bibliothek abbilden */
#define VSP_VERSION_SHARKL6	20	/* video_ip_version unseres Chips */
#define VSP_CODEC_MAX		8	/* VSP_H264_DEC (0) ... VSP_ENC (8) */
#define VSP_ACQUIRE_TIMEOUT_MS	500
#define VSP_COMPLETE_TIMEOUT_MS	200
#define VSP_STATUS_INTERRUPTED	BIT(30)
#define VSP_STATUS_TIMEOUT	BIT(31)
#define AON_AP_SYST_EB		BIT(5)	/* VSP_HW_INFO: Wert wie bei Unisoc (Bit gesetzt) */

/* IOMMU-Register am Anfang des VSP-Fensters (Bauart VAU, wie sprd-iommu.c) */
#define MMU_VERSION		0x00
#define MMU_CFG			0x04
#define MMU_FIRST_PPN		0x10
#define MMU_DEFAULT_PPN_RD	0x14
#define MMU_DEFAULT_PPN_WR	0x18
#define MMU_FIRST_VPN		0x1c
#define MMU_VPN_RANGE		0x20

/* Globale VSP-Register ab +0x1000 (Unisocs vsp_common.h) */
#define GLB_BASE		0x1000
#define VSP_INT_STS		0x00
#define VSP_INT_MASK		0x04
#define VSP_INT_CLR		0x08
#define VSP_INT_RAW		0x0c
#define VSP_AXI_STS		0x1c
#define VSP_INT_ALL		0x1fff	/* bekannt: BIT(0) BSM_BUF_OVF, BIT(4) VLD_ERR, BIT(5) TIMEOUT */

#define TEST_SIZE		SZ_64K

struct redmi_vsp_fh;

#define MS_MMU_N	(0x100 / 4)
#define MS_GLB_N	(0x438 / 4)
static const u16 ms_bsm_off[] = { 0x00, 0x04, 0x08, 0x18, 0x1c };
/*
 * Referenzbild-Adressen (Zerlegung von H264DecDecode_NALU, 30.11.): je Eintrag i der Referenzliste
 * schreibt die Bibliothek Y >> 4 nach 0x2400 + 4i, das zweite Feld des Bildeintrags >> 4 nach
 * 0x2500 + 4i und den Makroblock-Puffer >> 4 nach 0x2600 + 4i (0x2600 liest sie auch selbst in
 * printt_debug_register). Mitgelesen werden je 32 Eintraege.
 */
#define MS_REF_N	(3 * 32)
/*
 * Tabelle bei 0x3000 (Zerlegung von H264DecDecode_NALU, 02.12.): die Bibliothek schreibt per CPU
 * 0x12 Woerter dorthin (VSP_TABLE_TRANSFER, Ziel 0x3000). Mitgelesen werden genau diese 18 Woerter.
 */
#define MS_TAB_N	0x12
#define MS_N		(MS_MMU_N + MS_GLB_N + ARRAY_SIZE(ms_bsm_off) + MS_REF_N + MS_TAB_N)

struct redmi_vsp {
	struct device *dev;
	void __iomem *base;
	phys_addr_t phys;
	struct clk *clk_eb;
	struct clk *clk_core;
	struct reset_control *rst_core;
	struct reset_control *rst_global;
	int irq;
	atomic_t irq_count;

	struct miscdevice misc;
	struct semaphore hw_sem;	/* ACQUAIRE/RELEASE */
	spinlock_t owner_lock;
	struct redmi_vsp_fh *owner;	/* wer die Hardware gerade hat */
	atomic_t instances;
	u32 freq_level;
	u32 scene;

	struct page *schutz_seite;	/* Schutzzone am Fensterende */
	struct sg_table schutz_sgt;
	bool schutz_an;

	struct task_struct *ms_thread;	/* Mitschnitt */
	ktime_t ms_start;
	u32 ms_alt[MS_N];
};

struct redmi_vsp_map {
	struct list_head list;
	struct dma_buf *dmabuf;
	struct dma_buf_attachment *att;
	struct sg_table *sgt;
	u64 iova;
	u64 size;
};

struct redmi_vsp_fh {
	struct redmi_vsp *vsp;
	bool acquired;
	bool enabled;
	int codec_id;
	wait_queue_head_t wq;
	bool done;
	u32 int_status;
	struct mutex maps_lock;
	struct list_head maps;
};

/* ------------------------------------------------------------------ */
/* Takte, Interrupt, Reset                                            */

static int redmi_vsp_takt_an(struct redmi_vsp *vsp)
{
	int ret;

	ret = clk_prepare_enable(vsp->clk_core);
	if (ret)
		return ret;
	ret = clk_prepare_enable(vsp->clk_eb);
	if (ret)
		clk_disable_unprepare(vsp->clk_core);
	return ret;
}

static void redmi_vsp_takt_aus(struct redmi_vsp *vsp)
{
	clk_disable_unprepare(vsp->clk_eb);
	clk_disable_unprepare(vsp->clk_core);
}

/* alle Quellen maskieren und Anstehendes loeschen (nur mit Takt!) */
static void redmi_vsp_int_ruhe(struct redmi_vsp *vsp)
{
	writel(0, vsp->base + GLB_BASE + VSP_INT_MASK);
	writel(VSP_INT_ALL, vsp->base + GLB_BASE + VSP_INT_CLR);
}

static int redmi_vsp_reset(struct redmi_vsp *vsp)
{
	int ret;

	/* wie Unisocs VSP_RESET: beide Bits setzen, dann beide loeschen */
	ret = reset_control_assert(vsp->rst_core);
	if (ret)
		return ret;
	ret = reset_control_assert(vsp->rst_global);
	if (ret)
		goto out_core;
	udelay(10);
	ret = reset_control_deassert(vsp->rst_global);
out_core:
	reset_control_deassert(vsp->rst_core);
	return ret;
}

/*
 * Der Interrupt ist nur zwischen ENABLE und DISABLE (bzw. im Selbsttest)
 * eingeschaltet - also nur, wenn die Takte laufen.
 */
static irqreturn_t redmi_vsp_irq(int irq, void *data)
{
	struct redmi_vsp *vsp = data;
	void __iomem *g = vsp->base + GLB_BASE;
	struct redmi_vsp_fh *fh;
	u32 raw = readl(g + VSP_INT_RAW);

	if (!(raw & VSP_INT_ALL))
		return IRQ_NONE;
	atomic_inc(&vsp->irq_count);

	/* wie Unisoc: Masken auf 0, Anstehendes loeschen */
	redmi_vsp_int_ruhe(vsp);

	spin_lock(&vsp->owner_lock);
	fh = vsp->owner;
	if (fh) {
		fh->int_status |= raw & VSP_INT_ALL;
		fh->done = true;
		wake_up_interruptible(&fh->wq);
	}
	spin_unlock(&vsp->owner_lock);

	if (raw & (BIT(0) | BIT(4) | BIT(5)))
		dev_warn_ratelimited(vsp->dev, "Fehler-Interrupt: RAW 0x%08x\n", raw);
	return IRQ_HANDLED;
}

/* ------------------------------------------------------------------ */
/* Puffer ueber die IOMMU abbilden (dma-buf)                          */

static void redmi_vsp_map_frei(struct redmi_vsp_map *m)
{
	dma_buf_unmap_attachment_unlocked(m->att, m->sgt, DMA_BIDIRECTIONAL);
	dma_buf_detach(m->dmabuf, m->att);
	dma_buf_put(m->dmabuf);
	kfree(m);
}

/*
 * Cache-Abgleich. Die Puffer kommen aus dem gecachten system-Heap. Abgeglichen
 * wird sonst nur einmal beim Abbilden (GET_IOVA); die Android-Bibliothek
 * bildet ihre Puffer aber einmal ab und schreibt den Bitstrom danach fuer
 * jedes Bild neu hinein. Ohne Abgleich sieht der VSP veraltete Daten.
 * Vor dem Start (RESET) also zum Geraet, nach dem Bild (RELEASE/DISABLE)
 * zurueck zur CPU.
 */
static void redmi_vsp_sync(struct redmi_vsp_fh *fh, bool zum_geraet)
{
	struct redmi_vsp *vsp = fh->vsp;
	struct redmi_vsp_map *m;

	mutex_lock(&fh->maps_lock);
	list_for_each_entry(m, &fh->maps, list) {
		if (zum_geraet)
			dma_sync_sgtable_for_device(vsp->dev, m->sgt, DMA_BIDIRECTIONAL);
		else
			dma_sync_sgtable_for_cpu(vsp->dev, m->sgt, DMA_BIDIRECTIONAL);
	}
	mutex_unlock(&fh->maps_lock);
}

/* Fuer den Mitschnitt: alle abgebildeten Puffer mit den ersten Bytes (CPU-Sicht) */
static void redmi_vsp_maps_zeigen(struct redmi_vsp_fh *fh)
{
	struct redmi_vsp *vsp = fh->vsp;
	struct redmi_vsp_map *m;
	struct iosys_map map;

	mutex_lock(&fh->maps_lock);
	list_for_each_entry(m, &fh->maps, list) {
		if (!dma_buf_vmap_unlocked(m->dmabuf, &map) && !map.is_iomem) {
			dev_info(vsp->dev, "MS Puffer IOVA 0x%08llx %7llu Bytes: %*ph\n",
				 m->iova, m->size, 16, map.vaddr);
			dma_buf_vunmap_unlocked(m->dmabuf, &map);
		} else {
			dev_info(vsp->dev, "MS Puffer IOVA 0x%08llx %7llu Bytes\n", m->iova, m->size);
		}
	}
	mutex_unlock(&fh->maps_lock);
}

/*
 * Gegenprobe im laufenden Betrieb der Bibliothek: bei RESET sucht der Treiber
 * selbst einmal den Startcode im groessten Puffer der Bibliothek (dem
 * Strompuffer), genau wie vsp_forscher.py. Findet er ihn, ist die
 * Geraete-Sicht auf den Puffer in Ordnung und der Fehler liegt im Ablauf
 * der Bibliothek; findet er ihn nicht, sieht der VSP andere Daten als die CPU.
 */
static bool gegenprobe;
module_param(gegenprobe, bool, 0644);
MODULE_PARM_DESC(gegenprobe, "bei RESET selbst den Startcode im Strompuffer suchen");

static void redmi_vsp_gegenprobe(struct redmi_vsp_fh *fh)
{
	struct redmi_vsp *vsp = fh->vsp;
	void __iomem *g = vsp->base + GLB_BASE, *b = vsp->base + 0x8000;
	struct redmi_vsp_map *m, *gross = NULL;
	u32 b04, b18, b1c, axi, raw;
	int i;

	mutex_lock(&fh->maps_lock);
	list_for_each_entry(m, &fh->maps, list)
		if (!gross || m->size > gross->size)
			gross = m;
	if (!gross) {
		mutex_unlock(&fh->maps_lock);
		return;
	}
	writel(0xd0, g + 0x10);
	writel(0x4, g + 0x20);
	writel(lower_32_bits(gross->iova) >> 4, g + 0x80);
	writel(6, b + 0x08);
	writel(0xC0000000, b + 0x04);
	writel(0xC0FFFFFC, b + 0x00);
	for (i = 0; i < 5000; i++) {
		if (readl(b + 0x1c) & BIT(2))
			break;
		udelay(1);
	}
	b04 = readl(b + 0x04);
	b18 = readl(b + 0x18);
	b1c = readl(b + 0x1c);
	axi = readl(g + VSP_AXI_STS);
	raw = readl(g + VSP_INT_RAW);
	dev_info(vsp->dev, "MS Gegenprobe IOVA 0x%08llx: %s nach %d us, BSM04 %08x BSM18 %08x BSM1c %08x AXI %x RAW %x\n",
		 gross->iova, (b1c & BIT(2)) ? "STARTCODE" : "kein Startcode", i, b04, b18, b1c, axi, raw);
	mutex_unlock(&fh->maps_lock);
	/* Bus anhalten wie die Bibliothek; der folgende RESET raeumt den Rest */
	writel(3, g + 0x18);
	for (i = 0; i < 1000 && readl(g + VSP_AXI_STS); i++)
		udelay(1);
	writel(0, g + 0x18);
}

/*
 * Zweite Gegenprobe: zwei Suchen hintereinander wie die Bibliothek, aber in C
 * und damit so schnell wie sie. Zwischen "BSM+0x04 = 0" und der neuen
 * Einstellung wird 0, 1, 10 oder 100 us gewartet. Zeigt, ob die Bibliothek
 * schlicht zu schnell fuer die Bitstrom-Einheit ist.
 */
static bool gegenprobe2;
module_param(gegenprobe2, bool, 0644);
MODULE_PARM_DESC(gegenprobe2, "bei RESET zwei Suchen mit verschiedenen Pausen pruefen");

static bool gp_suche_l(void __iomem *g, void __iomem *b, u64 iova, u32 off, u32 laenge)
{
	int i;

	for (i = 0; i < 1000 && (readl(b + 0x18) & BIT(27)); i++)
		udelay(1);
	writel(lower_32_bits(iova + (off & ~0xfu)) >> 4, g + 0x80);
	writel(6, b + 0x08);
	writel(0xC0000000 | (off & 0xf), b + 0x04);
	writel(laenge, b + 0x00);
	for (i = 0; i < 262143; i++)
		if (readl(b + 0x1c) & BIT(2))
			return true;
	return false;
}

static void redmi_vsp_gegenprobe2(struct redmi_vsp_fh *fh)
{
	/*
	 * Zwischenschritt vor der 2. Suche. Python-Forscher (klappt) und C-Probe
	 * (scheitert) unterscheiden sich darin, dass Python vorher RAW liest.
	 */
	/*
	 * Laenge in BSM+0x00 wie die Bibliothek sie rechnet: (Ende - Versatz) | 0x80000000.
	 * Ihr "Ende" kommt aus Feld 196 der Eingabe; unser Testprogramm laesst es 0,
	 * dann ist die 1. Laenge 0x80000000 und die 2. 0xfffffffc.
	 */
	static const char * const art[] = { "c0fffffc", "wie Bib.", "Ende=2MiB", "Ende=NAL+4" };
	static const u32 l1[] = { 0xC0FFFFFC, 0x80000000, 0x80200000, 0x8000001e };
	static const u32 l2[] = { 0xC0FFFFFC, 0xFFFFFFFC, 0x801ffffc, 0x8000001a };
	struct redmi_vsp *vsp = fh->vsp;
	void __iomem *g = vsp->base + GLB_BASE, *b = vsp->base + 0x8000;
	struct redmi_vsp_map *m, *gross = NULL;
	unsigned int k;

	mutex_lock(&fh->maps_lock);
	list_for_each_entry(m, &fh->maps, list)
		if (!gross || m->size > gross->size)
			gross = m;
	if (!gross)
		goto aus;
	for (k = 0; k < ARRAY_SIZE(art); k++) {
		bool eins, zwei;
		u32 b34, za, zb, vor1c;
		int i;

		redmi_vsp_reset(vsp);
		writel(0xd0, g + 0x10);
		writel(0, g + 0x28);
		writel(0x4, g + 0x20);
		eins = gp_suche_l(g, b, gross->iova, 0, l1[k]);
		b34 = readl(b + 0x34);
		writel(readl(b + 0x38), g + 0x34);
		for (i = 0; i < 1000 && (readl(b + 0x18) & BIT(27)); i++)
			udelay(1);
		writel(0, b + 0x04);
		vor1c = readl(b + 0x1c);
		zwei = gp_suche_l(g, b, gross->iova, 4, l2[k]);
		za = readl(b + 0x04) & 0x3fffffff;
		udelay(50);
		zb = readl(b + 0x04) & 0x3fffffff;
		dev_info(vsp->dev, "MS Gegenprobe2 %-10s: 1. %s (BSM34 %x) | vor 2. BSM1c %x | 2. %s Zeiger %x -> %x %s\n",
			 art[k], eins ? "JA" : "NEIN", b34, vor1c, zwei ? "JA" : "NEIN",
			 za, zb, za == zb ? "STEHT" : "LAEUFT WEITER");
		writel(3, g + 0x18);
		for (i = 0; i < 1000 && readl(g + VSP_AXI_STS); i++)
			udelay(1);
		writel(0, g + 0x18);
	}
aus:
	mutex_unlock(&fh->maps_lock);
}

/* bei jedem RESET die ersten 48 Bytes des Strompuffers (CPU-Sicht) zeigen */
static bool strom_zeigen;
module_param(strom_zeigen, bool, 0644);

static void redmi_vsp_strom_zeigen(struct redmi_vsp_fh *fh)
{
	struct redmi_vsp_map *m, *gross = NULL;
	struct iosys_map map;

	mutex_lock(&fh->maps_lock);
	list_for_each_entry(m, &fh->maps, list)
		if (!gross || m->size > gross->size)
			gross = m;
	if (gross && !dma_buf_vmap_unlocked(gross->dmabuf, &map) && !map.is_iomem) {
		dev_info(fh->vsp->dev, "STROM %*ph\n", 48, map.vaddr);
		dma_buf_vunmap_unlocked(gross->dmabuf, &map);
	}
	mutex_unlock(&fh->maps_lock);
}

module_param(cache_abgleich, bool, 0644);
MODULE_PARM_DESC(cache_abgleich, "Puffer vor/nach jedem Bild mit dem Cache abgleichen");

static int redmi_vsp_get_iova(struct redmi_vsp_fh *fh, void __user *arg)
{
	struct redmi_vsp *vsp = fh->vsp;
	struct vsp_iommu_map_data d;
	struct redmi_vsp_map *m;
	int ret;

	if (copy_from_user(&d, arg, sizeof(d)))
		return -EFAULT;
	if (d.fd < 0)
		return -EINVAL;

	m = kzalloc(sizeof(*m), GFP_KERNEL);
	if (!m)
		return -ENOMEM;

	m->dmabuf = dma_buf_get(d.fd);
	if (IS_ERR(m->dmabuf)) {
		ret = PTR_ERR(m->dmabuf);
		goto err_free;
	}
	m->att = dma_buf_attach(m->dmabuf, vsp->dev);
	if (IS_ERR(m->att)) {
		ret = PTR_ERR(m->att);
		goto err_put;
	}
	m->sgt = dma_buf_map_attachment_unlocked(m->att, DMA_BIDIRECTIONAL);
	if (IS_ERR(m->sgt)) {
		ret = PTR_ERR(m->sgt);
		goto err_detach;
	}
	/*
	 * Mit IOMMU legt der DMA-Kern den ganzen Puffer an einem Stueck in den
	 * IOVA-Bereich - der VSP braucht genau eine Adresse.
	 */
	if (sg_dma_len(m->sgt->sgl) < m->dmabuf->size) {
		dev_err(vsp->dev, "Puffer nicht zusammenhaengend abgebildet (%u von %zu Bytes)\n",
			sg_dma_len(m->sgt->sgl), m->dmabuf->size);
		ret = -EINVAL;
		goto err_unmap;
	}
	m->iova = sg_dma_address(m->sgt->sgl);
	m->size = m->dmabuf->size;

	d.iova_addr = m->iova;
	d.size = m->size;
	if (copy_to_user(arg, &d, sizeof(d))) {
		ret = -EFAULT;
		goto err_unmap;
	}

	mutex_lock(&fh->maps_lock);
	list_add(&m->list, &fh->maps);
	mutex_unlock(&fh->maps_lock);
	dev_dbg(vsp->dev, "GET_IOVA fd %d: IOVA 0x%llx, %llu Bytes\n", d.fd, m->iova, m->size);
	return 0;

err_unmap:
	dma_buf_unmap_attachment_unlocked(m->att, m->sgt, DMA_BIDIRECTIONAL);
err_detach:
	dma_buf_detach(m->dmabuf, m->att);
err_put:
	dma_buf_put(m->dmabuf);
err_free:
	kfree(m);
	return ret;
}

static int redmi_vsp_free_iova(struct redmi_vsp_fh *fh, void __user *arg)
{
	struct vsp_iommu_map_data d;
	struct redmi_vsp_map *m, *gefunden = NULL;

	if (copy_from_user(&d, arg, sizeof(d)))
		return -EFAULT;

	mutex_lock(&fh->maps_lock);
	list_for_each_entry(m, &fh->maps, list) {
		if (m->iova == d.iova_addr && m->size == d.size) {
			list_del(&m->list);
			gefunden = m;
			break;
		}
	}
	mutex_unlock(&fh->maps_lock);

	if (!gefunden)
		return -EINVAL;
	redmi_vsp_map_frei(gefunden);
	return 0;
}

/* ------------------------------------------------------------------ */
/* Geraetedatei /dev/sprd_vsp                                         */

static u32 ms_off(unsigned int i)
{
	if (i < MS_MMU_N)
		return i * 4;
	if (i < MS_MMU_N + MS_GLB_N)
		return GLB_BASE + (i - MS_MMU_N) * 4;
	i -= MS_MMU_N + MS_GLB_N;
	if (i < ARRAY_SIZE(ms_bsm_off))
		return 0x8000 + ms_bsm_off[i];
	i -= ARRAY_SIZE(ms_bsm_off);
	if (i < MS_REF_N)
		return 0x2400 + (i / 32) * 0x100 + (i % 32) * 4;
	return 0x3000 + (i - MS_REF_N) * 4;
}

static void ms_vergleich(struct redmi_vsp *vsp, bool erstmal)
{
	s64 us = ktime_us_delta(ktime_get(), vsp->ms_start);
	unsigned int i;

	for (i = 0; i < MS_N; i++) {
		u32 v = readl(vsp->base + ms_off(i));

		if (!erstmal && v != vsp->ms_alt[i])
			dev_info(vsp->dev, "MS %8lld us  +%05x: %08x -> %08x\n",
				 us, ms_off(i), vsp->ms_alt[i], v);
		else if (erstmal && v)
			dev_info(vsp->dev, "MS start      +%05x: %08x\n", ms_off(i), v);
		vsp->ms_alt[i] = v;
	}
}

/*
 * Schnellmitschnitt: nach dem ersten RESET der Bibliothek 100 ms lang ohne
 * Pause sechs Register lesen (GLB+0x80, GLB+0x0c RAW, BSM+0x00/04/18/1c) und
 * jede Aenderung mit Nanosekunden festhalten. Ausgabe erst danach, damit das
 * Lesen nicht gebremst wird. Zeigt die beiden Startcode-Suchen der Bibliothek.
 */
static bool schnell;
module_param(schnell, bool, 0644);
MODULE_PARM_DESC(schnell, "nach RESET 100 ms ohne Pause mitschneiden (GLB80/RAW/BSM)");

#define SM_N		6
#define SM_MAX		3000
static const u16 sm_off[SM_N] = { 0x1080, 0x100c, 0x8000, 0x8004, 0x8018, 0x801c };
static struct { u32 ns; u8 reg; u32 wert; } sm_log[SM_MAX];
static atomic_t sm_laeuft;
static unsigned int sm_anzahl = 250;	/* nur der Anfang zaehlt; sonst laeuft dmesg ueber */
module_param(sm_anzahl, uint, 0644);
static unsigned int sm_reset_nr = 2;	/* der 1. RESET ist nur die Probesitzung der Bibliothek */
module_param(sm_reset_nr, uint, 0644);
static unsigned int sm_resets;
static struct task_struct *sm_faden;

static int sm_fn(void *data)
{
	struct redmi_vsp *vsp = data;
	u32 alt[SM_N], v;
	ktime_t t0 = ktime_get();
	unsigned int n = 0, i, runden = 0;
	s64 ns;

	for (i = 0; i < SM_N; i++) {
		alt[i] = readl(vsp->base + sm_off[i]);
		if (n < SM_MAX) {
			sm_log[n].ns = 0; sm_log[n].reg = i; sm_log[n].wert = alt[i]; n++;
		}
	}
	do {
		ns = ktime_to_ns(ktime_sub(ktime_get(), t0));
		for (i = 0; i < SM_N; i++) {
			v = readl(vsp->base + sm_off[i]);
			if (v != alt[i] && n < SM_MAX) {
				sm_log[n].ns = ns; sm_log[n].reg = i; sm_log[n].wert = v; n++;
				alt[i] = v;
			}
		}
		runden++;
	} while (ns < 100 * NSEC_PER_MSEC && n < min_t(unsigned int, sm_anzahl, SM_MAX) &&
		 !kthread_should_stop());

	dev_info(vsp->dev, "SM %u Aenderungen in %u Runden (%lld ns je Runde)\n",
		 n, runden, runden ? ns / runden : 0);
	for (i = 0; i < n; i++)
		dev_info(vsp->dev, "SM %9u ns  +%04x = %08x\n",
			 sm_log[i].ns, sm_off[sm_log[i].reg], sm_log[i].wert);
	atomic_set(&sm_laeuft, 2);	/* nur einmal je Laden */
	while (!kthread_should_stop())
		msleep(5);
	return 0;
}

static int ms_fn(void *data)
{
	struct redmi_vsp *vsp = data;

	while (!kthread_should_stop()) {
		ms_vergleich(vsp, false);
		usleep_range(80, 120);
	}
	return 0;
}

static void ms_an(struct redmi_vsp *vsp)
{
	if (!mitschnitt || vsp->ms_thread)
		return;
	vsp->ms_start = ktime_get();
	ms_vergleich(vsp, true);
	vsp->ms_thread = kthread_run(ms_fn, vsp, "vsp-mitschnitt");
	if (IS_ERR(vsp->ms_thread))
		vsp->ms_thread = NULL;
}

static void ms_aus(struct redmi_vsp *vsp)
{
	if (!vsp->ms_thread)
		return;
	kthread_stop(vsp->ms_thread);
	vsp->ms_thread = NULL;
	dev_info(vsp->dev, "MS ende nach %lld us\n", ktime_us_delta(ktime_get(), vsp->ms_start));
}

static int redmi_vsp_enable(struct redmi_vsp_fh *fh)
{
	struct redmi_vsp *vsp = fh->vsp;
	int ret;

	if (fh->enabled)
		return 0;
	ret = redmi_vsp_takt_an(vsp);
	if (ret)
		return ret;
	redmi_vsp_int_ruhe(vsp);
	fh->enabled = true;
	enable_irq(vsp->irq);
	ms_an(vsp);
	return 0;
}

static void redmi_vsp_disable(struct redmi_vsp_fh *fh)
{
	struct redmi_vsp *vsp = fh->vsp;

	if (!fh->enabled)
		return;
	ms_aus(vsp);	/* vor dem Abschalten der Takte: der Mitschnitt liest Register */
	if (sm_faden) {	/* ebenso der Schnellmitschnitt */
		kthread_stop(sm_faden);
		sm_faden = NULL;
	}
	/* erst den Interrupt aus, dann die Takte: der Handler liest Register */
	disable_irq(vsp->irq);
	redmi_vsp_int_ruhe(vsp);
	fh->enabled = false;
	redmi_vsp_takt_aus(vsp);
}

static void redmi_vsp_release_hw(struct redmi_vsp_fh *fh)
{
	struct redmi_vsp *vsp = fh->vsp;

	if (!fh->acquired)
		return;
	spin_lock_irq(&vsp->owner_lock);
	vsp->owner = NULL;
	spin_unlock_irq(&vsp->owner_lock);
	fh->acquired = false;
	up(&vsp->hw_sem);
}

static long redmi_vsp_ioctl(struct file *filp, unsigned int cmd, unsigned long arg)
{
	struct redmi_vsp_fh *fh = filp->private_data;
	struct redmi_vsp *vsp = fh->vsp;
	void __user *uarg = (void __user *)arg;
	u32 wert;
	long ret = 0;

	if (vsp->ms_thread)
		dev_info(vsp->dev, "MS %8lld us  ioctl %u\n",
			 ktime_us_delta(ktime_get(), vsp->ms_start), _IOC_NR(cmd));

	switch (cmd) {
	case VSP_CONFIG_FREQ:
		/* Takt bleibt vorerst fest bei 384 MHz; Stufe wird nur gemerkt */
		if (get_user(wert, (u32 __user *)uarg))
			return -EFAULT;
		vsp->freq_level = wert;
		break;
	case VSP_GET_FREQ:
		return put_user(vsp->freq_level, (u32 __user *)uarg);
	case VSP_ENABLE:
		return redmi_vsp_enable(fh);
	case VSP_DISABLE:
		if (cache_abgleich)
			redmi_vsp_sync(fh, false);
		redmi_vsp_disable(fh);
		break;
	case VSP_ACQUAIRE:
		if (fh->acquired)
			return 0;
		ret = down_timeout(&vsp->hw_sem, msecs_to_jiffies(VSP_ACQUIRE_TIMEOUT_MS));
		if (ret)
			return ret;
		fh->acquired = true;
		fh->done = false;
		fh->int_status = 0;
		spin_lock_irq(&vsp->owner_lock);
		vsp->owner = fh;
		spin_unlock_irq(&vsp->owner_lock);
		break;
	case VSP_RELEASE:
		if (cache_abgleich)
			redmi_vsp_sync(fh, false);
		redmi_vsp_release_hw(fh);
		break;
	case VSP_COMPLETE:
		if (!fh->acquired || !fh->enabled)
			return -EPERM;
		ret = wait_event_interruptible_timeout(fh->wq, fh->done,
				msecs_to_jiffies(VSP_COMPLETE_TIMEOUT_MS));
		spin_lock_irq(&vsp->owner_lock);
		wert = fh->int_status;
		if (ret == -ERESTARTSYS) {
			wert |= VSP_STATUS_INTERRUPTED;
			ret = -EINVAL;
		} else if (ret == 0) {
			wert |= VSP_STATUS_TIMEOUT;
			ret = -ETIMEDOUT;
		} else {
			ret = 0;
		}
		fh->int_status = 0;
		fh->done = false;
		spin_unlock_irq(&vsp->owner_lock);
		if (ret == -ETIMEDOUT) {
			dev_dbg(vsp->dev, "COMPLETE: Zeitueberschreitung, RAW 0x%08x\n",
				readl(vsp->base + GLB_BASE + VSP_INT_RAW));
			redmi_vsp_int_ruhe(vsp);
		}
		if (put_user(wert, (u32 __user *)uarg))
			return -EFAULT;
		break;
	case VSP_RESET:
		if (!fh->acquired)
			return -EPERM;
		if (vsp->ms_thread)
			redmi_vsp_maps_zeigen(fh);
		if (strom_zeigen)
			redmi_vsp_strom_zeigen(fh);
		if (gegenprobe)
			redmi_vsp_gegenprobe(fh);
		if (gegenprobe2)
			redmi_vsp_gegenprobe2(fh);
		if (schnell && ++sm_resets == sm_reset_nr &&
		    atomic_cmpxchg(&sm_laeuft, 0, 1) == 0) {
			ret = redmi_vsp_reset(vsp);
			sm_faden = kthread_run(sm_fn, vsp, "vsp-schnell");
			if (IS_ERR(sm_faden)) {
				sm_faden = NULL;
				atomic_set(&sm_laeuft, 0);
			}
			return ret;
		}
		if (cache_abgleich)
			redmi_vsp_sync(fh, true);
		return redmi_vsp_reset(vsp);
	case VSP_HW_INFO:
		/* Unisoc liefert hier das gesetzte AP_SYST_EB-Bit (AON APB_EB1) */
		return put_user(AON_AP_SYST_EB, (u32 __user *)uarg);
	case VSP_VERSION:
		return put_user(VSP_VERSION_SHARKL6, (u32 __user *)uarg);
	case VSP_GET_IOMMU_STATUS:
		return iommu_get_domain_for_dev(vsp->dev) ? 0 : -ENODEV;
	case VSP_GET_IOVA:
		return redmi_vsp_get_iova(fh, uarg);
	case VSP_FREE_IOVA:
		return redmi_vsp_free_iova(fh, uarg);
	case VSP_SET_CODEC_ID:
		if (get_user(wert, (u32 __user *)uarg))
			return -EFAULT;
		if (wert > VSP_CODEC_MAX)
			return -EINVAL;
		fh->codec_id = wert;
		break;
	case VSP_GET_CODEC_COUNTER:
		return put_user(atomic_read(&vsp->instances), (u32 __user *)uarg);
	case VSP_SET_SCENE:
		if (get_user(wert, (u32 __user *)uarg))
			return -EFAULT;
		vsp->scene = wert;
		break;
	case VSP_GET_SCENE:
		return put_user(vsp->scene, (u32 __user *)uarg);
	case VSP_SYNC_GSP:
		break;
	default:
		dev_dbg(vsp->dev, "unbekanntes ioctl 0x%x\n", cmd);
		return -ENOTTY;
	}
	return ret;
}

static int redmi_vsp_mmap(struct file *filp, struct vm_area_struct *vma)
{
	struct redmi_vsp_fh *fh = filp->private_data;
	unsigned long groesse = vma->vm_end - vma->vm_start;

	if (vma->vm_pgoff || groesse > SPRD_VSP_MAP_SIZE)
		return -EINVAL;
	vma->vm_page_prot = pgprot_noncached(vma->vm_page_prot);
	vm_flags_set(vma, VM_IO | VM_DONTEXPAND | VM_DONTDUMP);
	return remap_pfn_range(vma, vma->vm_start, fh->vsp->phys >> PAGE_SHIFT,
			       groesse, vma->vm_page_prot);
}

static int redmi_vsp_open(struct inode *inode, struct file *filp)
{
	struct redmi_vsp *vsp = container_of(filp->private_data, struct redmi_vsp, misc);
	struct redmi_vsp_fh *fh;
	int ret;

	fh = kzalloc(sizeof(*fh), GFP_KERNEL);
	if (!fh)
		return -ENOMEM;
	fh->vsp = vsp;
	init_waitqueue_head(&fh->wq);
	mutex_init(&fh->maps_lock);
	INIT_LIST_HEAD(&fh->maps);

	ret = pm_runtime_resume_and_get(vsp->dev);	/* Strom an */
	if (ret) {
		kfree(fh);
		return ret;
	}
	atomic_inc(&vsp->instances);
	filp->private_data = fh;
	return 0;
}

static int redmi_vsp_release(struct inode *inode, struct file *filp)
{
	struct redmi_vsp_fh *fh = filp->private_data;
	struct redmi_vsp *vsp = fh->vsp;
	struct redmi_vsp_map *m, *tmp;

	/* aufraeumen, falls die Bibliothek abgestuerzt ist */
	redmi_vsp_disable(fh);
	redmi_vsp_release_hw(fh);
	list_for_each_entry_safe(m, tmp, &fh->maps, list) {
		list_del(&m->list);
		redmi_vsp_map_frei(m);
	}
	atomic_dec(&vsp->instances);
	pm_runtime_put(vsp->dev);
	kfree(fh);
	return 0;
}

static const struct file_operations redmi_vsp_fops = {
	.owner = THIS_MODULE,
	.open = redmi_vsp_open,
	.release = redmi_vsp_release,
	.unlocked_ioctl = redmi_vsp_ioctl,
	.compat_ioctl = compat_ptr_ioctl,
	.mmap = redmi_vsp_mmap,
};

/* ------------------------------------------------------------------ */
/* Selbsttest beim Laden (Etappe 3a/3b)                               */

static void redmi_vsp_regs_zeigen(struct redmi_vsp *vsp, const char *wann)
{
	void __iomem *g = vsp->base + GLB_BASE;

	dev_info(vsp->dev, "%s: GLB INT_STS 0x%08x MASK 0x%08x RAW 0x%08x AXI_STS 0x%08x | MMU CFG 0x%08x FIRST_PPN 0x%08x FIRST_VPN 0x%08x\n",
		 wann, readl(g + VSP_INT_STS), readl(g + VSP_INT_MASK),
		 readl(g + VSP_INT_RAW), readl(g + VSP_AXI_STS),
		 readl(vsp->base + MMU_CFG), readl(vsp->base + MMU_FIRST_PPN),
		 readl(vsp->base + MMU_FIRST_VPN));
}

static void redmi_vsp_maptest(struct redmi_vsp *vsp)
{
	struct iommu_domain *dom = iommu_get_domain_for_dev(vsp->dev);
	dma_addr_t iova;
	phys_addr_t phys;
	void *buf;

	if (!dom) {
		dev_err(vsp->dev, "keine IOMMU-Domaene - iommus im Geraetebaum?\n");
		return;
	}
	buf = dma_alloc_coherent(vsp->dev, TEST_SIZE, &iova, GFP_KERNEL);
	if (!buf) {
		dev_err(vsp->dev, "dma_alloc_coherent(%u) fehlgeschlagen\n", TEST_SIZE);
		return;
	}
	phys = iommu_iova_to_phys(dom, iova);
	dev_info(vsp->dev, "Puffer %u KiB: IOVA 0x%llx -> phys 0x%llx (%s)\n",
		 TEST_SIZE / SZ_1K, (u64)iova, (u64)phys,
		 phys && iova <= dom->geometry.aperture_end ?
		 "abgebildet" : "NICHT abgebildet");
	dma_free_coherent(vsp->dev, TEST_SIZE, buf, iova);
}

static int redmi_vsp_selbsttest(struct redmi_vsp *vsp)
{
	struct device *dev = vsp->dev;
	u32 mask;
	int ret;

	ret = pm_runtime_resume_and_get(dev);
	if (ret)
		return ret;
	ret = redmi_vsp_takt_an(vsp);
	if (ret)
		goto out_pm;
	dev_info(dev, "Selbsttest: vsp-clk %lu Hz, MMU VERSION 0x%08x\n",
		 clk_get_rate(vsp->clk_core), readl(vsp->base + MMU_VERSION));

	/* Reset-Beweis: Muster in die Maske, ein echter Reset loescht es */
	writel(BIT(0) | BIT(4) | BIT(5), vsp->base + GLB_BASE + VSP_INT_MASK);
	redmi_vsp_regs_zeigen(vsp, "vor Reset ");
	ret = redmi_vsp_reset(vsp);
	if (ret) {
		dev_err(dev, "Reset fehlgeschlagen: %d\n", ret);
		goto out_clk;
	}
	redmi_vsp_regs_zeigen(vsp, "nach Reset");
	mask = readl(vsp->base + GLB_BASE + VSP_INT_MASK);
	dev_info(dev, "Reset-Probe: MASK nach Reset 0x%08x (%s)\n", mask,
		 mask ? "NICHT zurueckgesetzt" : "zurueckgesetzt");

	redmi_vsp_int_ruhe(vsp);
	atomic_set(&vsp->irq_count, 0);
	enable_irq(vsp->irq);
	msleep(100);
	disable_irq(vsp->irq);
	dev_info(dev, "Interrupt %d: in 100 ms %d mal ausgeloest (erwartet: 0)\n",
		 vsp->irq, atomic_read(&vsp->irq_count));

	redmi_vsp_maptest(vsp);
out_clk:
	redmi_vsp_takt_aus(vsp);
out_pm:
	pm_runtime_put(dev);
	return ret;
}

/* ------------------------------------------------------------------ */

static void redmi_vsp_schutz(struct redmi_vsp *vsp)
{
	struct iommu_domain *dom = iommu_get_domain_for_dev(vsp->dev);
	unsigned int n = schutz_mib * (SZ_1M / PAGE_SIZE), i;
	struct scatterlist *sg;
	dma_addr_t anfang;
	int ret;

	if (!schutz_mib || !dom)
		return;
	/* Abbilden schreibt das IOMMU-Update-Register: nur mit Strom und Takt */
	if (pm_runtime_resume_and_get(vsp->dev)) {
		dev_warn(vsp->dev, "Schutzzone: VSP laesst sich nicht einschalten\n");
		return;
	}
	vsp->schutz_seite = alloc_page(GFP_KERNEL | __GFP_ZERO | GFP_DMA32);
	if (!vsp->schutz_seite) {
		pm_runtime_put(vsp->dev);
		return;
	}
	if (sg_alloc_table(&vsp->schutz_sgt, n, GFP_KERNEL))
		goto weg_seite;
	for_each_sgtable_sg(&vsp->schutz_sgt, sg, i)
		sg_set_page(sg, vsp->schutz_seite, PAGE_SIZE, 0);
	ret = dma_map_sgtable(vsp->dev, &vsp->schutz_sgt, DMA_BIDIRECTIONAL,
			      DMA_ATTR_SKIP_CPU_SYNC);
	if (ret) {
		dev_warn(vsp->dev, "Schutzzone: Abbilden fehlgeschlagen (%d)\n", ret);
		goto weg_tabelle;
	}
	vsp->schutz_an = true;
	pm_runtime_put(vsp->dev);
	anfang = sg_dma_address(vsp->schutz_sgt.sgl);
	if (anfang + (u64)schutz_mib * SZ_1M - 1 == dom->geometry.aperture_end)
		dev_info(vsp->dev, "Schutzzone: IOVA %pad..0x%llx (%u MiB, eine Nullseite)\n",
			 &anfang, (u64)dom->geometry.aperture_end, schutz_mib);
	else
		dev_warn(vsp->dev, "Schutzzone liegt NICHT am Fensterende: IOVA %pad, Fensterende 0x%llx\n",
			 &anfang, (u64)dom->geometry.aperture_end);
	return;

weg_tabelle:
	sg_free_table(&vsp->schutz_sgt);
weg_seite:
	__free_page(vsp->schutz_seite);
	vsp->schutz_seite = NULL;
	pm_runtime_put(vsp->dev);
}

static void redmi_vsp_schutz_weg(struct redmi_vsp *vsp)
{
	if (vsp->schutz_an && !pm_runtime_resume_and_get(vsp->dev)) {
		dma_unmap_sgtable(vsp->dev, &vsp->schutz_sgt, DMA_BIDIRECTIONAL,
				  DMA_ATTR_SKIP_CPU_SYNC);
		pm_runtime_put_sync(vsp->dev);
	}
	if (vsp->schutz_seite) {
		sg_free_table(&vsp->schutz_sgt);
		__free_page(vsp->schutz_seite);
	}
}

static int redmi_vsp_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct redmi_vsp *vsp;
	struct resource *res;
	int ret;

	vsp = devm_kzalloc(dev, sizeof(*vsp), GFP_KERNEL);
	if (!vsp)
		return -ENOMEM;
	vsp->dev = dev;
	sema_init(&vsp->hw_sem, 1);
	spin_lock_init(&vsp->owner_lock);
	atomic_set(&vsp->instances, 0);

	/*
	 * Das Fenster beginnt mit den IOMMU-Registern, die sprd-iommu schon
	 * belegt hat: abbilden, ohne den Bereich anzufordern.
	 */
	res = platform_get_resource(pdev, IORESOURCE_MEM, 0);
	if (!res)
		return -ENODEV;
	vsp->phys = res->start;
	vsp->base = devm_ioremap(dev, res->start, resource_size(res));
	if (!vsp->base)
		return -ENOMEM;

	vsp->clk_eb = devm_clk_get(dev, "enable");
	if (IS_ERR(vsp->clk_eb))
		return dev_err_probe(dev, PTR_ERR(vsp->clk_eb), "Takt enable\n");
	vsp->clk_core = devm_clk_get(dev, "core");
	if (IS_ERR(vsp->clk_core))
		return dev_err_probe(dev, PTR_ERR(vsp->clk_core), "Takt core\n");
	vsp->rst_core = devm_reset_control_get_exclusive(dev, "core");
	if (IS_ERR(vsp->rst_core))
		return dev_err_probe(dev, PTR_ERR(vsp->rst_core), "Reset core\n");
	vsp->rst_global = devm_reset_control_get_exclusive(dev, "global");
	if (IS_ERR(vsp->rst_global))
		return dev_err_probe(dev, PTR_ERR(vsp->rst_global), "Reset global\n");

	vsp->irq = platform_get_irq(pdev, 0);
	if (vsp->irq < 0)
		return vsp->irq;
	/* erst einschalten, wenn die Takte laufen (ENABLE bzw. Selbsttest) */
	ret = devm_request_irq(dev, vsp->irq, redmi_vsp_irq, IRQF_NO_AUTOEN,
			       dev_name(dev), vsp);
	if (ret)
		return dev_err_probe(dev, ret, "Interrupt %d\n", vsp->irq);

	ret = dma_set_mask_and_coherent(dev, DMA_BIT_MASK(32));
	if (ret)
		return dev_err_probe(dev, ret, "DMA-Maske\n");
	/*
	 * Die Bibliothek braucht jeden Puffer als EIN zusammenhaengendes IOVA-Stueck. Ohne diese Zeile
	 * teilt der DMA-Kern die Abbildung in Abschnitte von hoechstens 64 KiB (Standard), GET_IOVA
	 * lehnt dann alles ab, was groesser ist (30.11.: Bildpuffer ab 352x288, Makroblock-Puffer).
	 */
	dma_set_max_seg_size(dev, UINT_MAX);

	platform_set_drvdata(pdev, vsp);
	ret = devm_pm_runtime_enable(dev);
	if (ret)
		return ret;

	redmi_vsp_schutz(vsp);	/* vor jeder anderen Abbildung, damit sie oben landet */

	if (selbsttest) {
		ret = redmi_vsp_selbsttest(vsp);
		if (ret) {
			redmi_vsp_schutz_weg(vsp);
			return ret;
		}
	}

	vsp->misc.minor = MISC_DYNAMIC_MINOR;
	vsp->misc.name = "sprd_vsp";
	vsp->misc.fops = &redmi_vsp_fops;
	vsp->misc.parent = dev;
	ret = misc_register(&vsp->misc);
	if (ret) {
		redmi_vsp_schutz_weg(vsp);
		return dev_err_probe(dev, ret, "/dev/sprd_vsp\n");
	}

	dev_info(dev, "bereit: /dev/sprd_vsp (VSP-Version %d)\n", VSP_VERSION_SHARKL6);
	return 0;
}

static void redmi_vsp_remove(struct platform_device *pdev)
{
	struct redmi_vsp *vsp = platform_get_drvdata(pdev);

	misc_deregister(&vsp->misc);
	redmi_vsp_schutz_weg(vsp);
}

static const struct of_device_id redmi_vsp_of_match[] = {
	{ .compatible = "sprd,ums9230-vsp" },
	{ }
};
MODULE_DEVICE_TABLE(of, redmi_vsp_of_match);

static struct platform_driver redmi_vsp_driver = {
	.probe = redmi_vsp_probe,
	.remove = redmi_vsp_remove,
	.driver = {
		.name = "redmi-vsp",
		.of_match_table = redmi_vsp_of_match,
	},
};
module_platform_driver(redmi_vsp_driver);

MODULE_IMPORT_NS("DMA_BUF");
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Redmi A5: Video-Decoder (VSP) - Strom, IOMMU, Reset, Interrupt, /dev/sprd_vsp");
