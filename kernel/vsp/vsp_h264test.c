// SPDX-License-Identifier: GPL-2.0
/*
 * vsp_h264test: laesst Unisocs H.264-Bibliothek (libomx_avcdec_hw_sprd.so oder
 * der Software-Zwilling libomx_avcdec_sw_sprd.so) ein H.264-Video (Annex B)
 * dekodieren - in einer Android-Chroot auf unserem mainline-Linux, mit
 * /dev/sprd_vsp und /dev/dma_heap/system.
 *
 * Die Strukturen unten sind UNSERE Beschreibung der Schnittstelle, erarbeitet
 * aus dem Maschinencode der Bibliothek (Interoperabilitaet) und Unisocs
 * Apache-2.0-Huelle SPRDAVCDecoder.cpp. Unbekannte Felder sind als "frei"
 * gekennzeichnet und werden mit 0 belegt.
 *
 * Bauen (PC, Android NDK):
 *   $NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android35-clang \
 *       -O2 -Wall -rdynamic -o vsp_h264test vsp_h264test.c -ldl
 *   (-rdynamic: unser property_get unten ersetzt das aus libcutils)
 * Aufruf (in der Chroot):
 *   /test/vsp_h264test /vendor/lib64/libomx_avcdec_hw_sprd.so /test/test.h264 176 144 /test/aus
 * Ergebnis: /test/aus/bild_NNN.nv12 in Ausgabereihenfolge, dazu ein Protokoll.
 *
 * Messmodus (VSP_MESSEN=1): misst jeden H264DecDecode-Aufruf mit der
 * monotonen Uhr, schreibt keine Bilddateien und gibt weder Zeilen je
 * NAL-Einheit noch die Meldungen der Bibliothek aus (Bildschirmausgabe ueber
 * SSH wuerde die Messung verfaelschen). Am Ende eine Zusammenfassung:
 * Bilder, Zeit je Bild (Mittel, kleinste, groesste) und Bilder je Sekunde.
 *
 * Schreibspur (VSP_SPUR=Datei): Das Programm biegt mmap/munmap/ioctl der
 * Bibliothek in deren Sprungtabelle (GOT) auf eigene Funktionen um. Bildet die Bibliothek die VSP-Register ab, bekommt sie einen
 * gesperrten Speicherbereich; jeder Zugriff darauf loest SIGSEGV aus, der
 * Behandler fuehrt ihn auf den echten Registern aus und schreibt
 * Art/Versatz/Wert ins Protokoll (auch Register, die sich nicht zuruecklesen
 * lassen). ioctl-Aufrufe auf /dev/sprd_vsp stehen als Markierungen dazwischen.
 * Zeilen: "W 01028 00000001", "R 0100c 00000000", "I 6d08 0".
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdarg.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <signal.h>
#include <ucontext.h>
#include <sys/syscall.h>
#include <link.h>
#include <elf.h>

/* --- Schreibspur: Registerzugriffe der Bibliothek mitschreiben --- */
#ifndef SPUR_GERAET
#define SPUR_GERAET "/dev/sprd_vsp"
#endif
static int spur_an = -1;			/* -1 = noch nicht geprueft */
static volatile uint8_t *spur_echt;		/* echte Register */
static uint8_t *spur_falsch;			/* gesperrter Bereich fuer die Bibliothek */
static size_t spur_len;
static int spur_fd = -1;
struct spur_e { uint32_t art_off; uint64_t wert; };
#define SPUR_MAX (1u << 21)
static struct spur_e *spur;
static uint32_t spur_n, spur_unbekannt;

static void spur_merken(char art, uint32_t off, uint64_t wert)
{
	if (spur && spur_n < SPUR_MAX) {
		spur[spur_n].art_off = ((uint32_t)art << 24) | (off & 0xffffff);
		spur[spur_n].wert = wert;
		spur_n++;
	}
}

static int ist_vsp(int fd)
{
	struct stat a, b;
	return fd >= 0 && fstat(fd, &a) == 0 && S_ISCHR(a.st_mode) &&
	       stat(SPUR_GERAET, &b) == 0 && a.st_rdev == b.st_rdev;
}

/* Lade-/Speicherbefehl (AArch64, Ganzzahl) auf dem gesperrten Bereich nachmachen */
static void spur_behandler(int sig, siginfo_t *si, void *kontext)
{
	ucontext_t *uc = kontext;
	uint64_t *x = (uint64_t *)uc->uc_mcontext.regs;
	uint8_t *fa = (uint8_t *)si->si_addr;
	uint32_t ins, groesse, opc, rt, off;
	volatile uint8_t *e;
	uint64_t v = 0;

	(void)sig;
	if (!spur_falsch || fa < spur_falsch || fa >= spur_falsch + spur_len)
		goto fremd;
	ins = *(uint32_t *)uc->uc_mcontext.pc;
	if (((ins >> 27) & 7) != 7 || ((ins >> 26) & 1))
		goto unbekannt;				/* kein Ganzzahl-Lade/Speicherbefehl */
	groesse = ins >> 30;
	opc = (ins >> 22) & 3;
	rt = ins & 31;
	if (((ins >> 24) & 3) == 1) {
		/* vorzeichenloser Versatz */
	} else if (((ins >> 24) & 3) == 0) {
		uint32_t art = (ins >> 10) & 3, rn = (ins >> 5) & 31;
		int64_t imm9 = ((int64_t)(((ins >> 12) & 0x1ff) << 23)) >> 23;

		if ((ins >> 21) & 1) {
			if (art != 2)
				goto unbekannt;			/* Registerversatz */
		} else if (art == 1 || art == 3) {	/* nach-/vorindiziert: Basis nachfuehren */
			if (rn == 31)
				goto unbekannt;
			x[rn] = (uint64_t)(uintptr_t)fa + (art == 1 ? imm9 : 0);
		} else if (art != 0) {
			goto unbekannt;
		}
	} else {
		goto unbekannt;
	}
	off = (uint32_t)(fa - spur_falsch);
	e = spur_echt + off;
	if (opc == 0) {					/* speichern */
		v = rt == 31 ? 0 : x[rt];
		switch (groesse) {
		case 0: *(volatile uint8_t *)e = (uint8_t)v; v &= 0xff; break;
		case 1: *(volatile uint16_t *)e = (uint16_t)v; v &= 0xffff; break;
		case 2: *(volatile uint32_t *)e = (uint32_t)v; v &= 0xffffffff; break;
		default: *(volatile uint64_t *)e = v; break;
		}
		spur_merken('W', off, v);
	} else {					/* laden (opc 2/3: mit Vorzeichen) */
		switch (groesse) {
		case 0: v = *(volatile uint8_t *)e; if (opc >= 2) v = (uint64_t)(int64_t)(int8_t)v; break;
		case 1: v = *(volatile uint16_t *)e; if (opc >= 2) v = (uint64_t)(int64_t)(int16_t)v; break;
		case 2: v = *(volatile uint32_t *)e; if (opc >= 2) v = (uint64_t)(int64_t)(int32_t)v; break;
		default: v = *(volatile uint64_t *)e; break;
		}
		if (opc == 3)
			v &= 0xffffffff;
		if (rt != 31)
			x[rt] = v;
		spur_merken('R', off, v);
	}
	uc->uc_mcontext.pc += 4;
	return;
unbekannt:
	spur_unbekannt++;
	spur_merken('?', (uint32_t)(fa - spur_falsch), ins);
fremd:
	signal(SIGSEGV, SIG_DFL);			/* echter Fehler: beim Wiederholen abstuerzen */
}

static void spur_pruefen(void)
{
	struct sigaction sa;

	if (spur_an >= 0)
		return;
	spur_an = getenv("VSP_SPUR") != NULL;
	if (!spur_an)
		return;
	fprintf(stderr, "SPUR: an, Ziel %s\n", getenv("VSP_SPUR"));
	spur = (struct spur_e *)syscall(__NR_mmap, NULL, SPUR_MAX * sizeof(*spur),
					PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
	memset(&sa, 0, sizeof(sa));
	sa.sa_sigaction = spur_behandler;
	sa.sa_flags = SA_SIGINFO;
	sigaction(SIGSEGV, &sa, NULL);
}

static void *spur_mmap(void *adr, size_t len, int prot, int flags, int fd, off_t off)
{
	void *r = (void *)syscall(__NR_mmap, adr, len, prot, flags, fd, off);

	spur_pruefen();
	if (spur_an && r != MAP_FAILED && !spur_falsch && ist_vsp(fd)) {
		spur_echt = r;
		spur_len = len;
		spur_fd = fd;
		spur_falsch = (uint8_t *)syscall(__NR_mmap, NULL, len, PROT_NONE,
						 MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
		fprintf(stderr, "SPUR: Register %p (%zu Bytes) -> gesperrt %p\n", r, len, spur_falsch);
		return spur_falsch;
	}
	return r;
}

static int spur_munmap(void *adr, size_t len)
{
	if (spur_falsch && adr == spur_falsch) {
		syscall(__NR_munmap, (void *)spur_echt, spur_len);
		spur_falsch = NULL;
	}
	return (int)syscall(__NR_munmap, adr, len);
}

static int spur_ioctl(int fd, unsigned long anf, ...)
{
	va_list ap;
	void *arg;
	long r;

	va_start(ap, anf);
	arg = va_arg(ap, void *);
	va_end(ap);
	r = syscall(__NR_ioctl, fd, anf, arg);
	if (spur_an > 0 && fd == spur_fd)
		spur_merken('I', (uint32_t)anf & 0xffff, (uint64_t)r);
	return (int)r;
}

/*
 * PLT-Haken: in der Sprungtabelle (GOT) der geladenen Bibliothek mmap/munmap/ioctl auf unsere
 * Funktionen umbiegen. Noetig unter Android: der Linker bindet die versionierten libc-Symbole
 * der Bibliothek (mmap@LIBC) nicht an gleichnamige Funktionen des Programms.
 */
struct haken_such { const char *teil; int gesetzt; };

static uintptr_t haken_adr(uintptr_t basis, uintptr_t wert)
{
	return wert < basis ? basis + wert : wert;	/* glibc traegt Adressen schon versetzt ein, bionic nicht */
}

static int haken_eins(struct dl_phdr_info *info, size_t groesse, void *daten)
{
	struct haken_such *s = daten;
	const ElfW(Dyn) *dyn = NULL;
	const ElfW(Sym) *sym = NULL;
	const char *str = NULL;
	const ElfW(Rela) *rel = NULL;
	size_t relgr = 0, i;
	int k;

	(void)groesse;
	if (!info->dlpi_name || !strstr(info->dlpi_name, s->teil))
		return 0;
	for (k = 0; k < info->dlpi_phnum; k++)
		if (info->dlpi_phdr[k].p_type == PT_DYNAMIC)
			dyn = (const ElfW(Dyn) *)(info->dlpi_addr + info->dlpi_phdr[k].p_vaddr);
	for (; dyn && dyn->d_tag != DT_NULL; dyn++) {
		if (dyn->d_tag == DT_SYMTAB)
			sym = (const ElfW(Sym) *)haken_adr(info->dlpi_addr, dyn->d_un.d_ptr);
		else if (dyn->d_tag == DT_STRTAB)
			str = (const char *)haken_adr(info->dlpi_addr, dyn->d_un.d_ptr);
		else if (dyn->d_tag == DT_JMPREL)
			rel = (const ElfW(Rela) *)haken_adr(info->dlpi_addr, dyn->d_un.d_ptr);
		else if (dyn->d_tag == DT_PLTRELSZ)
			relgr = dyn->d_un.d_val;
	}
	if (!sym || !str || !rel)
		return 0;
	for (i = 0; i < relgr / sizeof(*rel); i++) {
		const char *n = str + sym[ELF64_R_SYM(rel[i].r_info)].st_name;
		void *ziel = NULL;
		uintptr_t *slot = (uintptr_t *)(info->dlpi_addr + rel[i].r_offset);
		uintptr_t seite = (uintptr_t)slot & ~(uintptr_t)4095;

		if (!strcmp(n, "mmap") || !strcmp(n, "mmap64"))
			ziel = (void *)spur_mmap;
		else if (!strcmp(n, "munmap"))
			ziel = (void *)spur_munmap;
		else if (!strcmp(n, "ioctl"))
			ziel = (void *)spur_ioctl;
		if (!ziel)
			continue;
		syscall(__NR_mprotect, (void *)seite, 4096, PROT_READ | PROT_WRITE);
		*slot = (uintptr_t)ziel;
		s->gesetzt++;
	}
	fprintf(stderr, "SPUR: %s: %d Eintraege umgebogen\n", info->dlpi_name, s->gesetzt);
	return 1;
}

static void spur_haken(const char *teil)
{
	struct haken_such s = { teil, 0 };

	spur_pruefen();
	if (spur_an > 0)
		dl_iterate_phdr(haken_eins, &s);
}

static void spur_schreiben(void)
{
	const char *pfad = getenv("VSP_SPUR");
	FILE *f;
	uint32_t i;

	if (!spur || !pfad || !(f = fopen(pfad, "w")))
		return;
	for (i = 0; i < spur_n; i++)
		fprintf(f, "%c %05x %08llx\n", spur[i].art_off >> 24, spur[i].art_off & 0xffffff,
			(unsigned long long)spur[i].wert);
	fclose(f);
	fprintf(stderr, "SPUR: %u Eintraege (%u unbekannte Befehle) -> %s\n", spur_n, spur_unbekannt, pfad);
}

/* --- dma-buf-Heap (linux/dma-heap.h, linux/dma-buf.h) --- */
struct heap_alloc { uint64_t len; uint32_t fd; uint32_t fd_flags; uint64_t heap_flags; };
#define DMA_HEAP_IOCTL_ALLOC _IOWR('H', 0x0, struct heap_alloc)
struct dmabuf_sync { uint64_t flags; };
#define DMA_BUF_IOCTL_SYNC _IOW('b', 0, struct dmabuf_sync)
#define SYNC_START	0
#define SYNC_END	4
#define SYNC_READ	1
#define SYNC_WRITE	2

/* --- Schnittstelle der Bibliothek (64 Bit, Stand 2026) --- */
struct vsp_handle {			/* wird von der Bibliothek beschrieben */
	void *intern;			/* @0  Zustand der Bibliothek */
	void *userdata;			/* @8  an die Rueckrufe */
	int (*bind_cb)(void *ud, void *kopf);	/* @16 Referenzbild festhalten */
	int (*unbind_cb)(void *ud, void *kopf);	/* @24 Referenzbild freigeben */
	int (*extmem_cb)(void *ud, unsigned long a, unsigned long b, unsigned long c); /* @32 */
	/* @40 Speicher fuer Makroblock-Daten je Bild ("VSP_mbinfoMemCb is NULL" in
	 * H264Dec_init_picture): (userdata, Groesse, Zeiger auf IOVA) -> >= 0 ok */
	int (*mbinfo_cb)(void *ud, unsigned int groesse, unsigned long *iova);
	uint8_t frei[80];		/* Reserve, falls neuere Felder folgen */
};

struct vsp_puffer {			/* 40 Byte (H264DecMemInit: +0x28) */
	uint8_t *zeiger;		/* @0 */
	uint64_t iova;			/* @8  Adresse fuer den VSP */
	uint32_t groesse;		/* @16 */
	int32_t anzahl;			/* @20 */
	uint8_t *intern_zeiger;		/* @24 */
	int32_t intern_groesse;		/* @32 */
	int32_t frei;			/* @36 */
};
#define PUFFER_HW_UNGECACHT	1	/* Index im Feld fuer H264DecMemInit */
#define PUFFER_SW_GECACHT	3
#define PUFFER_ANZAHL		4

struct vsp_format {			/* @32 yuv_format laut H264DecInit */
	int32_t standard;		/* @0  4 = H.264 */
	int32_t breite;			/* @4 */
	int32_t hoehe;			/* @8 */
	int32_t extra_len;		/* @12 */
	void *extra;			/* @16 */
	uint64_t extra_iova;		/* @24 */
	int32_t yuv_format;		/* @32 2 = NV12 */
	int32_t frei;
};

struct vsp_init_param {			/* 4. Argument von H264DecInit */
	uint32_t a;			/* @0  Bedeutung unbekannt -> 0 */
	uint32_t operating_rate;	/* @4  laut Protokolltext */
};

struct vsp_eingabe {			/* >= 200 Byte */
	uint8_t *strom;			/* @0 */
	uint64_t strom_iova;		/* @8 */
	uint32_t laenge;		/* @16 rein: Bytes, raus: verbraucht */
	int32_t letztes;		/* @20 beLastFrm */
	int32_t erwarte_i;		/* @24 expected_IVOP */
	int32_t frei1;
	int64_t pts;			/* @32 */
	int32_t anzeigen;		/* @40 beDisplayed */
	int32_t fehler_pakete;		/* @44 */
	uint32_t fehler_pos[30];	/* @48 .. 168 */
	uint8_t neu[64];		/* @168 neue Felder (Skalierer u. a.) -> 0 */
};

struct vsp_ausgabe {			/* >= 144 Byte */
	uint8_t *y, *u, *v;		/* @0 @8 @16 */
	uint32_t breite, hoehe;		/* @24 @28 */
	int32_t gedreht;		/* @32 */
	int32_t frei1;
	int64_t pts;			/* @40 */
	int32_t bild_gueltig;		/* @48 frameEffective */
	int32_t fehler_mb;		/* @52 */
	void *kopf;			/* @56 pBufferHeader */
	int32_t neuer_puffer;		/* @64 */
	int32_t bild_id;		/* @68 */
	uint8_t neu[128];		/* @72 neue Felder */
};

typedef int (*f_init)(struct vsp_handle *, struct vsp_puffer *, struct vsp_format *, struct vsp_init_param *);
typedef int (*f_meminit)(struct vsp_handle *, struct vsp_puffer *);
typedef int (*f_decode)(struct vsp_handle *, struct vsp_eingabe *, struct vsp_ausgabe *);
typedef int (*f_info)(struct vsp_handle *, void *);
typedef int (*f_cap)(struct vsp_handle *, void *);
typedef int (*f_release)(struct vsp_handle *);
typedef void (*f_setrec)(struct vsp_handle *, uint8_t *, uint8_t *, void *, int32_t, int32_t);
typedef int (*f_lastdsp)(struct vsp_handle *, void **, int32_t *, int64_t *);
typedef int (*f_getiova)(struct vsp_handle *, int, unsigned long *, size_t *, int);
typedef int (*f_freeiova)(struct vsp_handle *, unsigned long, size_t, int);

static f_init H264DecInit;
static f_meminit H264DecMemInit;
static f_decode H264DecDecode;
static f_info H264DecGetInfo;
static f_cap H264GetCodecCapability;
static f_release H264DecRelease;
static f_setrec H264Dec_SetCurRecPic;
static f_lastdsp H264Dec_GetLastDspFrm;
static f_getiova H264Dec_get_iova;
static f_freeiova H264Dec_free_iova;

/* --- unsere Puffer --- */
struct dmabuf {
	int fd;
	size_t groesse;
	uint8_t *adr;
	unsigned long iova;
};

#define MAX_BILDER	16
struct bild {
	struct dmabuf b;
	int refs;		/* von bind/unbind */
	int id;
};

static int heap = -1;
static struct vsp_handle handle;
static struct bild bilder[MAX_BILDER];
static int anzahl_bilder;
static struct dmabuf extra;
static size_t bild_groesse;
static const char *ausgabe_ordner;
static int ausgegeben;
static int hw;			/* Hardware-Bibliothek? dann IOVAs holen */
static int messen;		/* VSP_MESSEN=1: nur Zeiten, keine Dateien */
static unsigned long log_zeilen;	/* Meldungen der Bibliothek (im Messmodus verschluckt) */

static double jetzt_ms(void)
{
	struct timespec t;

	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec * 1000.0 + t.tv_nsec / 1e6;
}

static int dmabuf_neu(struct dmabuf *d, size_t n)
{
	struct heap_alloc a = { .len = n, .fd_flags = O_RDWR | O_CLOEXEC };

	if (ioctl(heap, DMA_HEAP_IOCTL_ALLOC, &a)) {
		perror("DMA_HEAP_IOCTL_ALLOC");
		return -1;
	}
	d->fd = (int)a.fd;
	d->groesse = n;
	d->adr = mmap(NULL, n, PROT_READ | PROT_WRITE, MAP_SHARED, d->fd, 0);
	if (d->adr == MAP_FAILED) {
		perror("mmap dmabuf");
		return -1;
	}
	memset(d->adr, 0, n);
	d->iova = 0;
	if (hw) {
		size_t s = 0;
		int r = H264Dec_get_iova(&handle, d->fd, &d->iova, &s, 0);

		if (r || !d->iova) {
			fprintf(stderr, "get_iova fd %d: %d\n", d->fd, r);
			return -1;
		}
	}
	return 0;
}

static void dmabuf_sync(struct dmabuf *d, uint64_t f)
{
	struct dmabuf_sync s = { .flags = f };

	ioctl(d->fd, DMA_BUF_IOCTL_SYNC, &s);
}

static void hexdump(const char *was, const void *p, size_t n)
{
	const uint8_t *b = p;
	size_t i;

	printf("  %s:", was);
	for (i = 0; i < n; i++)
		printf("%s%02x", i % 16 ? " " : "\n    ", b[i]);
	printf("\n");
}

/* --- Rueckrufe der Bibliothek --- */
static int cb_bind(void *ud, void *kopf)
{
	struct bild *b = kopf;

	(void)ud;
	if (b >= bilder && b < bilder + MAX_BILDER)
		b->refs++;
	return 0;
}

static int cb_unbind(void *ud, void *kopf)
{
	struct bild *b = kopf;

	(void)ud;
	if (b >= bilder && b < bilder + MAX_BILDER && b->refs > 0)
		b->refs--;
	return 0;
}

static int cb_extmem(void *ud, unsigned long a, unsigned long b, unsigned long c)
{
	struct vsp_puffer p[PUFFER_ANZAHL];
	size_t n = (size_t)(unsigned int)a;
	int i;

	(void)ud;
	printf("extmem_cb: a=0x%lx b=0x%lx c=0x%lx -> %zu Bytes\n", a, b, c, n);
	if (!n || n > 256u << 20)
		return -1;
	if (extra.adr) {
		fprintf(stderr, "extmem_cb zum zweiten Mal - Neuzuteilung noch nicht eingebaut\n");
		return -1;
	}
	if (dmabuf_neu(&extra, n))
		return -1;
	memset(p, 0, sizeof(p));
	/* Hardware: Index 1 (fuer den VSP, IOVA); Software: Index 3 (nur CPU) */
	i = hw ? PUFFER_HW_UNGECACHT : PUFFER_SW_GECACHT;
	p[i].zeiger = extra.adr;
	p[i].iova = extra.iova;
	p[i].groesse = (uint32_t)n;
	printf("  Zusatzspeicher: %zu Bytes, IOVA 0x%lx\n", n, extra.iova);
	return H264DecMemInit(&handle, p) ? -1 : 0;
}

#define MAX_MBINFO	32
static struct dmabuf mbinfo[MAX_MBINFO];
static int anzahl_mbinfo;

/* je Bild ein Puffer fuer die Makroblock-Daten; die Bibliothek bekommt die IOVA */
static int cb_mbinfo(void *ud, unsigned int groesse, unsigned long *iova)
{
	struct dmabuf *d;

	(void)ud;
	if (!groesse || groesse > 64u << 20 || anzahl_mbinfo >= MAX_MBINFO || !iova)
		return -1;
	d = &mbinfo[anzahl_mbinfo];
	if (dmabuf_neu(d, ((size_t)groesse + 4095) & ~(size_t)4095))
		return -1;
	anzahl_mbinfo++;
	*iova = d->iova;
	printf("mbinfo_cb: %u Bytes, IOVA 0x%lx (Nr. %d)\n", groesse, d->iova, anzahl_mbinfo);
	return 0;
}

static struct bild *freies_bild(void)
{
	static int naechstes;
	int i;

	for (i = 0; i < MAX_BILDER; i++) {
		struct bild *b = &bilder[(naechstes + i) % MAX_BILDER];

		if (b->refs == 0) {
			naechstes = (int)(b - bilder) + 1;
			return b;
		}
	}
	return NULL;
}

static void bild_schreiben(struct bild *b, int64_t pts)
{
	char name[512];
	FILE *f;

	if (messen) {		/* nur zaehlen */
		ausgegeben++;
		return;
	}
	dmabuf_sync(&b->b, SYNC_START | SYNC_READ);
	snprintf(name, sizeof(name), "%s/bild_%03d.nv12", ausgabe_ordner, ausgegeben);
	f = fopen(name, "wb");
	if (f) {
		fwrite(b->b.adr, 1, bild_groesse, f);
		fclose(f);
	}
	dmabuf_sync(&b->b, SYNC_END | SYNC_READ);
	printf("  -> %s (Puffer %d, pts %lld)\n", name, b->id, (long long)pts);
	ausgegeben++;
}

/* naechste NAL-Einheit (mit Startcode) im Annex-B-Strom */
static size_t naechste_nal(const uint8_t *d, size_t n, size_t pos, size_t *anfang)
{
	size_t i = pos;

	while (i + 3 <= n && !(d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 1))
		i++;
	if (i + 3 > n)
		return 0;
	*anfang = (i > 0 && d[i - 1] == 0) ? i - 1 : i;
	i += 3;
	while (i + 3 <= n && !(d[i] == 0 && d[i + 1] == 0 && (d[i + 2] == 1 ||
		(d[i + 2] == 0 && i + 4 <= n && d[i + 3] == 1))))
		i++;
	if (i + 3 > n)
		i = n;
	return i - *anfang;
}

#define HOLE(name) do { \
	*(void **)&name = dlsym(lib, #name); \
	if (!name) { fprintf(stderr, "fehlt: %s\n", #name); return 1; } } while (0)

/*
 * Ersatz fuer libcutils' property_get: In der Chroot laeuft kein Android-init,
 * also gibt es keine Systemeigenschaften. Die Bibliothek fragt u. a.
 * ro.boot.ddrsize, ro.boot.auto.efuse, ro.boot.auto.lowv und
 * vendor.h264dec.hw.trace ab. Werte kommen aus /test/props.txt
 * (Zeilen "name=wert"); jede Anfrage wird protokolliert.
 */
int property_get(const char *key, char *value, const char *default_value)
{
	char zeile[256];
	FILE *f = fopen("/test/props.txt", "r");
	size_t kl = strlen(key);
	int n = -1;

	if (f) {
		while (fgets(zeile, sizeof(zeile), f)) {
			if (!strncmp(zeile, key, kl) && zeile[kl] == '=') {
				char *w = zeile + kl + 1;

				w[strcspn(w, "\r\n")] = 0;
				snprintf(value, 92, "%s", w);	/* PROP_VALUE_MAX = 92 */
				n = (int)strlen(value);
				break;
			}
		}
		fclose(f);
	}
	if (n < 0) {
		if (default_value) {
			snprintf(value, 92, "%s", default_value);
			n = (int)strlen(value);
		} else {
			value[0] = 0;
			n = 0;
		}
		fprintf(stderr, "property_get %s -> Standard \"%s\"\n", key, value);
	} else {
		fprintf(stderr, "property_get %s -> \"%s\" (props.txt)\n", key, value);
	}
	return n;
}

/*
 * Ersatz fuer liblogs Ausgabe: liblog verwirft je nach Systemeigenschaften
 * Meldungen unterhalb von INFO - ohne Android-init wissen wir nicht, wo die
 * Grenze liegt. Hier kommt jede Meldung der Bibliothek ungefiltert nach
 * stderr, mit Prioritaet (2 V, 3 D, 4 I, 5 W, 6 E).
 */
int __android_log_vprint(int prio, const char *tag, const char *fmt, va_list ap)
{
	static const char p[] = "??VDIWEF";

	log_zeilen++;
	if (messen && prio < 6)	/* im Messmodus nur Fehler zeigen */
		return 1;
	fprintf(stderr, "LOG %c/%s: ", (prio >= 0 && prio < 8) ? p[prio] : '?', tag ? tag : "-");
	vfprintf(stderr, fmt, ap);
	fputc('\n', stderr);
	return 1;
}

int __android_log_print(int prio, const char *tag, const char *fmt, ...)
{
	va_list ap;
	int r;

	va_start(ap, fmt);
	r = __android_log_vprint(prio, tag, fmt, ap);
	va_end(ap);
	return r;
}

int __android_log_write(int prio, const char *tag, const char *text)
{
	return __android_log_print(prio, tag, "%s", text);
}

int main(int argc, char **argv)
{
	struct vsp_puffer intern = { 0 };
	struct vsp_format fmt = { 0 };
	struct vsp_init_param ip = { 0 };
	struct dmabuf strom;
	uint8_t info[128], cap[32];
	uint8_t *daten;
	size_t laenge, pos = 0, anfang, nal;
	int breite, hoehe, r, i, nr = 0;
	int bilder_dek = 0;		/* Slice-NAL-Einheiten (Typ 1 und 5) */
	double t, dt, summe = 0, kleinste = 1e9, groesste = 0, start;
	void *lib;
	FILE *f;

	if (argc != 6) {
		fprintf(stderr, "Aufruf: %s <bibliothek.so> <video.h264> <breite> <hoehe> <ausgabeordner>\n", argv[0]);
		return 1;
	}
	breite = atoi(argv[3]);
	hoehe = atoi(argv[4]);
	ausgabe_ordner = argv[5];
	mkdir(ausgabe_ordner, 0755);
	hw = strstr(argv[1], "_hw_") != NULL;
	messen = getenv("VSP_MESSEN") && getenv("VSP_MESSEN")[0] == '1';
	bild_groesse = (size_t)((breite + 15) & ~15) * ((hoehe + 15) & ~15) * 3 / 2;

	f = fopen(argv[2], "rb");
	if (!f) {
		perror(argv[2]);
		return 1;
	}
	fseek(f, 0, SEEK_END);
	laenge = (size_t)ftell(f);
	fseek(f, 0, SEEK_SET);
	daten = malloc(laenge);
	if (!daten || fread(daten, 1, laenge, f) != laenge)
		return 1;
	fclose(f);

	{
		/* Heap waehlbar: VSP_HEAP=/dev/dma_heap/<name> (Standard: system) */
		const char *hp = getenv("VSP_HEAP");

		if (!hp || !*hp)
			hp = "/dev/dma_heap/system";
		heap = open(hp, O_RDONLY | O_CLOEXEC);
		if (heap < 0) {
			perror(hp);
			return 1;
		}
		printf("Heap: %s\n", hp);
		setvbuf(stdout, NULL, _IOLBF, 0);	/* zeilenweise, auch in einer Pipe */
	}

	lib = dlopen(argv[1], RTLD_NOW);
	if (!lib) {
		fprintf(stderr, "dlopen: %s\n", dlerror());
		return 1;
	}
	spur_haken(strrchr(argv[1], '/') ? strrchr(argv[1], '/') + 1 : argv[1]);
	HOLE(H264DecInit);
	HOLE(H264DecMemInit);
	HOLE(H264DecDecode);
	HOLE(H264DecGetInfo);
	HOLE(H264GetCodecCapability);
	HOLE(H264DecRelease);
	HOLE(H264Dec_SetCurRecPic);
	HOLE(H264Dec_GetLastDspFrm);
	if (hw) {
		HOLE(H264Dec_get_iova);
		HOLE(H264Dec_free_iova);
	}
	printf("Bibliothek: %s (%s), Video %zu Bytes, %dx%d\n", argv[1],
	       hw ? "Hardware" : "Software", laenge, breite, hoehe);

	handle.userdata = &handle;
	handle.bind_cb = cb_bind;
	handle.unbind_cb = cb_unbind;
	handle.extmem_cb = cb_extmem;
	handle.mbinfo_cb = cb_mbinfo;

	intern.groesse = 1 << 20;		/* wie Unisocs Huelle: 1 MiB */
	intern.zeiger = calloc(1, intern.groesse);
	fmt.standard = 4;			/* H.264 */
	fmt.yuv_format = 2;			/* NV12 */

	r = H264DecInit(&handle, &intern, &fmt, &ip);
	printf("H264DecInit: %d\n", r);
	if (r)
		return 2;
	memset(cap, 0, sizeof(cap));
	r = H264GetCodecCapability(&handle, cap);
	printf("H264GetCodecCapability: %d (Profil %u, Level %u, max %ux%u)\n", r,
	       ((uint32_t *)cap)[0], ((uint32_t *)cap)[1], ((uint32_t *)cap)[2], ((uint32_t *)cap)[3]);

	/* Strompuffer 2 MiB und Ausgabebilder */
	if (dmabuf_neu(&strom, 2 << 20))
		return 3;
	for (i = 0; i < MAX_BILDER; i++) {
		if (dmabuf_neu(&bilder[i].b, (bild_groesse + 4095) & ~(size_t)4095))
			return 3;
		bilder[i].id = i;
		anzahl_bilder++;
	}
	printf("Puffer: Strom IOVA 0x%lx, %d Bilder zu %zu Bytes (Bild 0 IOVA 0x%lx)\n",
	       strom.iova, anzahl_bilder, bild_groesse, bilder[0].b.iova);

	start = jetzt_ms();
	while ((nal = naechste_nal(daten, laenge, pos, &anfang))) {
		struct vsp_eingabe ein;
		struct vsp_ausgabe aus;
		struct bild *b = freies_bild();
		const uint8_t *k = daten + anfang + (daten[anfang + 2] == 1 ? 3 : 4);

		pos = anfang + nal;
		if (!b) {
			fprintf(stderr, "kein freier Ausgabepuffer\n");
			break;
		}
		dmabuf_sync(&strom, SYNC_START | SYNC_WRITE);
		memcpy(strom.adr, daten + anfang, nal);
		/*
		 * Endmarke 00 00 00 01 hinter die NAL-Einheit (Standard; VSP_NACHLAUF=0
		 * schaltet ab). Die Bibliothek schreibt sie selbst auch, aber erst nach
		 * dem Cache-Abgleich - im gecachten Puffer sieht der VSP sie dann nicht
		 * (vsp_forscher.py satzende, 29.11.).
		 */
		if (!getenv("VSP_NACHLAUF") || getenv("VSP_NACHLAUF")[0] != '0') {
			static const uint8_t sc[4] = { 0, 0, 0, 1 };

			memcpy((uint8_t *)strom.adr + nal, sc, 4);
		}
		dmabuf_sync(&strom, SYNC_END | SYNC_WRITE);

		H264Dec_SetCurRecPic(&handle, b->b.adr, (uint8_t *)b->b.iova, b, b->id, b->b.fd);

		memset(&ein, 0, sizeof(ein));
		memset(&aus, 0, sizeof(aus));
		ein.strom = strom.adr;
		ein.strom_iova = strom.iova;
		ein.laenge = (uint32_t)nal;
		ein.anzeigen = 1;
		ein.pts = nr;
		/*
		 * Feld @196: die Bibliothek legt es in ihren Zustand und rechnet daraus
		 * die Laenge fuer die Bitstrom-Einheit, (Wert - Versatz) | 0x80000000
		 * (BSM+0x00, H264Dec_cfg_bsm). Mit 0 wird die Laenge der 2. Startcode-
		 * Suche 0xfffffffc und die Einheit sucht ins Leere (Mitschnitt 29.11.).
		 * VSP_ENDE=puffer (Standard): Groesse des Strompuffers - mit "nal"
		 * (NAL-Laenge + 4) scheitert das bitweise Lesen der Kopfdaten
		 * (read_bits, Fehler 8; 30.11.); VSP_ENDE=0: wie anfangs.
		 */
		{
			const char *e = getenv("VSP_ENDE");
			uint32_t ende = (uint32_t)strom.groesse;

			if (e && !strcmp(e, "nal"))
				ende = (uint32_t)nal + 4;
			else if (e && !strcmp(e, "0"))
				ende = 0;
			memcpy((uint8_t *)&ein + 196, &ende, sizeof(ende));
		}

		t = jetzt_ms();
		r = H264DecDecode(&handle, &ein, &aus);
		dt = jetzt_ms() - t;
		if ((k[0] & 0x1f) == 1 || (k[0] & 0x1f) == 5) {
			bilder_dek++;
			summe += dt;
			if (dt < kleinste)
				kleinste = dt;
			if (dt > groesste)
				groesste = dt;
		}
		if (r && messen)
			printf("NAL %d Typ %d: Decode %d\n", nr, k[0] & 0x1f, r);
		if (messen)
			goto weiter;
		printf("NAL %2d Typ %2d, %5zu Bytes: Decode %d, verbraucht %u, gueltig %d, Kopf %p, id %d, %ux%u\n",
		       nr, k[0] & 0x1f, nal, r, ein.laenge, aus.bild_gueltig, aus.kopf,
		       aus.bild_id, aus.breite, aus.hoehe);
		if (nr < 4)
			hexdump("Ausgabe-Struktur", &aus, 144);
		fflush(stdout);
weiter:
		if (aus.bild_gueltig && aus.kopf)
			bild_schreiben(aus.kopf, aus.pts);
		if ((k[0] & 0x1f) == 7 && !messen) {
			memset(info, 0, sizeof(info));
			r = H264DecGetInfo(&handle, info);
			printf("  GetInfo %d: Profil %u, %ux%u\n", r, ((uint32_t *)info)[0],
			       ((uint32_t *)info)[1], ((uint32_t *)info)[2]);
		}
		nr++;
	}

	t = jetzt_ms() - start;

	/* restliche Bilder abholen */
	for (;;) {
		void *kopf = NULL;
		int32_t id = -1;
		int64_t pts = 0;

		if (H264Dec_GetLastDspFrm(&handle, &kopf, &id, &pts) || !kopf)
			break;
		if (!messen)
			printf("GetLastDspFrm: Kopf %p, id %d, pts %lld\n", kopf, id, (long long)pts);
		bild_schreiben(kopf, pts);
	}

	printf("H264DecRelease: %d\n", H264DecRelease(&handle));
	printf("fertig: %d NAL-Einheiten, %d Bilder ausgegeben\n", nr, ausgegeben);
	if (messen && bilder_dek > 0)
		printf("MESSUNG %s %dx%d: %d Bilder, Decode je Bild %.2f ms (min %.2f, max %.2f) = %.1f Bilder/s; "
		       "Schleife gesamt %.0f ms = %.1f Bilder/s; %lu Meldungen der Bibliothek\n",
		       hw ? "hw" : "sw", breite, hoehe, bilder_dek, summe / bilder_dek, kleinste, groesste,
		       1000.0 * bilder_dek / summe, t, 1000.0 * bilder_dek / t, log_zeilen);
	spur_schreiben();
	return 0;
}
