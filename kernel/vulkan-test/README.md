# vulkan-test – Test für den Out-of-Tree-PanVK

Kleiner Userspace-Test für den gebauten PanVK auf dem Redmi A5. Er läuft über
`/dev/dri/renderD128`, nicht über kbase oder `/dev/mali0`. Das Treiber-Bundle liegt in
[`driver/`](driver/) und wird vom Test nicht neu gebaut.

## Inhalt

- `vulkan_test.c` – legt Instance, Device, Storage Buffer, Compute-Pipeline und Descriptor Set an,
  dispatch 256 Work Items und liest das Ergebnis zurück.
- `compute.comp` – Quelle des Shader: `data[i] = i + 123u`.
- `panvk_test.spv` – vorkompiliertes SPIR-V, damit kein `glslangValidator` nötig ist.
- `driver/` – `libvulkan_panfrost.so`, `libSPIRV-Tools.so`, ICD-JSON, `SHA256SUMS`,
  `install-driver.sh`.
- `vulkan-test.sh` – kompiliert `vulkan_test.c`, zeigt `vulkaninfo --summary` und führt den Test aus.
- `collect-proof.sh` – installiert den Treiber und schreibt ein vollständiges Protokoll nach
  `/tmp/panvk-proof.log`.
- `deploy-driver.sh` – kopiert nur `driver/` auf das Handy und installiert es dort.

## Voraussetzungen auf dem Handy

```
sudo apt update
sudo apt install gcc libvulkan-dev vulkan-tools
```

Für `collect-proof.sh` zusätzlich `vkcube` und Wayland. Für `vulkan-test.sh` ist `vkcube` nicht nötig.

## Bauen und testen

Vom PC (WLAN-Standardadresse wie in `deploy-driver.sh`):

```
scp -r kernel/vulkan-test farrizdesignpro@192.168.1.7:/tmp/
ssh farrizdesignpro@192.168.1.7 'cd /tmp/vulkan-test && ./driver/install-driver.sh && ./vulkan-test.sh'
```

Oder nur den Treiber aktualisieren:

```
./kernel/vulkan-test/deploy-driver.sh
```

Auf dem Handy:

```
cd /tmp/vulkan-test
./driver/install-driver.sh
./vulkan-test.sh
./vulkan-test.sh --help
```

Den Shader bei Bedarf neu bauen:

```
sudo apt install glslang-tools
glslangValidator -V compute.comp -o panvk_test.spv
```

## Erwartete Ausgabe

`vulkaninfo --summary` zeigt:

```
deviceName = Mali-G57 MC1
driverID = DRIVER_ID_MESA_PANVK
driverName = panvk
conformanceVersion = 0.0.0.0
```

Der Compute-Test endet mit:

```
device=Mali-G57 MC1 api=1.3.359
compute_queue_family=0
results[0..3]=123 124 125 126
checked=256 bad=0
COMPUTE_OK
```

`libvulkan_panfrost.so` hat SHA256
`7327b25f6650f37dceed3405e04b03d5d711593fa5b561fb240086734a91ba37`.
Die Prüfsumme aller drei Treiberdateien steht in `driver/SHA256SUMS` und wird von
`install-driver.sh` vor dem Installieren geprüft.

## Vollständiges Belegprotokoll

```
cd /tmp/vulkan-test
./collect-proof.sh
cat /tmp/panvk-proof.log
```

Das Protokoll enthält Datum, Kernel, ICD-JSON, `file`, SHA256, `VK_LOADER_DEBUG=all vulkaninfo`,
`vkcube --wsi wayland --c 60 --suppress_popups` und den Compute-Test. Belegt am 17.12.2026:
`vkcube_exit=0`, `compute_exit=0`.

Der Treiber ist out-of-tree und nicht Vulkan-conform; dieser Test belegt keine Conformance und keine
allgemeine Spielekompatibilität.
