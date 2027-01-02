# Terminal hardware selection

Phase 6 of the [implementation plan](implementation-plan.md). Written on 2 January 2027.

> [!IMPORTANT]
> This is a choice made from documents. Nothing has been bought, connected or measured. Values marked *estimate* have no manufacturer figure behind them and must be measured on the first development set.

**In short:** an ESP32-S3 module, a Grow R503Pro fingerprint sensor, a 3.5 inch colour touch display, a temperature-compensated clock, scans stored in the module's own encrypted flash, USB-C power with a backup battery, and optional wired Ethernet.

The weakest part is the security of the sensor. Read [the sensor's security limits](fingerprint-sensor-security.md) before selling a terminal.

## Block diagram

```mermaid
flowchart LR
  USB["USB-C, 5 V 2 A"] --> PROT["Fuse and ESD protection"]
  PROT --> CHG["BQ25185 charger and power path"]
  BAT["Li-ion cell"] <--> CHG
  CHG --> REG["TPS63802, 3.3 V"]
  REG --> MCU["ESP32-S3-WROOM-1-N16R8<br/>Wi-Fi, encrypted flash"]
  REG --> SW["Load switch"] --> FP
  FP["R503Pro sensor<br/>matches the finger"] <-->|UART| MCU
  LCD["3.5 inch display"] <-->|"SPI, I2C touch"| MCU
  RTC["Clock with coin cell"] <-->|I2C| MCU
  ETH["W5500 Ethernet, optional"] <-->|SPI| MCU
  MCU --> OUT["Buzzer and status LED"]
  TAMP["Case-open switch"] --> MCU
  MCU -->|HTTPS| SRV["Django server"]
```

The regulator also supplies the display, the clock and the Ethernet chip.

## Chosen parts

| Job | Choice | Why |
| --- | --- | --- |
| Processor | ESP32-S3-WROOM-1-N16R8 | Wi-Fi, 16 MB flash, signed start-up, encrypted flash, and a unit that signs with a key software cannot read. 36,445 in stock at Mouser at $5.04 for 100 ([October 2026][s3price]). |
| Fingerprint sensor | Grow R503Pro, UART version | 1,500 fingerprints, IP65, 3.3 V, matches inside the sensor, one-piece orders at about $16 |
| Display | 3.5 inch IPS, 320 x 480, ST7796S with FT6336U touch | Room for a name, department, time and status in large letters, in Amharic or English. Touch gives a PIN pad without extra parts. |
| Clock | DS3231 on the development set, RV-3032-C7 on our own board | Both correct themselves for temperature |
| Scan storage | A 4 MB encrypted area in the module's flash | Covered by flash encryption, with no card to remove or work loose |
| Ethernet | W5500, fitted as an option | Wi-Fi alone is a risk in large buildings |
| Power | USB-C 5 V, BQ25185 charger, TPS63802 regulator | The terminal keeps working through a power cut |
| PoE | An external PoE to USB-C splitter | Avoids designing an isolated supply for the first board |

## Fingerprint sensors compared

| | AS608 (named in the current sketch) | R503 | **R503Pro** | HLK-ZW101 | FPC2534 | Suprema SFM Slim |
| --- | --- | --- | --- | --- | --- | --- |
| Type | Optical | Capacitive | Capacitive | Capacitive | Capacitive | Optical |
| Fingerprints held | 162 (the same page also says 120) | 200 | **1,500** | 50 | 45 | 22,000 |
| Supply | 3.3 to 5 V | 3.3 V | 3.3 V | 2.6 to 3.6 V | 3.0 to 3.6 V | 3.3 or 5 V |
| Signals | TTL, level not stated | 3.3 V | 3.3 V | 3.3 V | 0.7 x supply or more for "high" | UART, level not stated |
| Current while reading | About 120 mA | 20 mA | 20 mA | 35 to 45 mA | 17 to 21 mA | Not stated |
| False accept, false reject | 0.001%, 1% | 0.001%, 1% | 0.001%, 1% | 0.0001%, 3% | 0.001%, 3.5 to 5% | Not stated on the pages read |
| Template can be read out | Yes, in this command family | Yes | Yes | Not stated | Yes, over the encrypted link once a key is set | Not stated |
| Link to the processor | Plain | Plain, 4-byte password | Plain, 4-byte password | Not stated | AES-GCM, 128 or 256 bit, off until a key is set | "Packet data encryption", no details |
| Fake finger detection | None stated | None stated | None stated | Reports a live touch, no test result | None stated | Yes |
| Working temperature | -20 to 50 °C | -20 to 60 °C | -20 to 60 °C | -20 to 70 °C | See datasheet | -10 to 50 °C |
| Price for one | 1,900 birr for a comparable DY50 in Addis Ababa | $39.95 at Adafruit | $15.50 to $17 | Not checked | $59.95 on a SparkFun board | Not published |
| Source | [Seller sheet][as608], [commands][zfm] | [Manual 1.4][r503], [price][r503price] | [Manual 1.1][r503pro], [maker][r503made], [shop][r503shop] | [Specification][zw101] | [Specification][fpc], [supplement][fpcsup], [price][fpcprice] | [Datasheet][sfm], [product page][sfmpage] |

The percentages are the makers' own claims. No independent test was found.

**Why not the others**

- **AS608:** it holds too few people, uses an optical window and draws six times the current. It stays supported by the old sketch.
- **R503:** a good sensor, but 200 fingerprints is 100 people with two fingers each.
- **ZW101 and FPC2534:** 50 and 45 fingerprints suit a door lock, not an employer. FPC2534 is the best protected of the small ones.
- **SFM Slim:** the right direction for hospitals and government. It needs a quote from Suprema, and its brochure is from 2018, so ask whether it is still made. It could become a premium model later.

The firmware must reach the sensor through one interface, as the plan already says, so that a premium sensor can be added without a rewrite.

### How many people one terminal can serve

The sensor holds 1,500 fingerprints, but two figures in its manual suggest a lower limit:

- **Wrong person.** The manual gives a false accept rate below 0.001% and does not say whether that is for one comparison or for a whole search. If it is for one comparison, a stranger's chance of matching somebody grows with the number stored: about 0.5% with 500 fingerprints and 1.5% with 1,500.
- **Speed.** The manual allows up to 10 ms for each fingerprint searched. At that limit 1,500 would take 15 seconds and 500 would take 5. The maker's shop page says under 0.3 seconds in total. Only a measurement settles this.

**Until measured, plan for 250 people with two fingers each on one terminal.** Larger sites use more terminals, or a PIN followed by a finger, which compares against one person only.

One seller page lists 200 fingerprints in one table and 1,500 elsewhere for the same R503Pro. Read the capacity from the sensor (`ReadSysPara`) on delivery, and return it if it says 200.

Fingerprints are stored in each sensor separately. For the first version, a person who uses two terminals enrolls on both.

## Processor

Facts from the [module datasheet][s3] and the [chip datasheet][s3chip]:

- Supply 3.0 to 3.6 V. Peak current 355 mA while sending on Wi-Fi.
- The flash is rated for at least 100,000 erase cycles and 20 years.
- Pins 35, 36 and 37 are used inside this module, so nothing may be connected to them. Pins 0, 3, 45 and 46 set how the chip starts, so avoid them for anything that could pull them at power-on.
- The N16R8 version is rated to 65 °C. With error correction switched on for its extra memory, the datasheet allows 85 °C. Switch it on, because a closed case in the sun gets hot.

**Pins are enough, but tight.** The module offers 30 pins after the exclusions above, counting pin 0 for the start button. The full design needs 29:

| Use | Pins |
| --- | --- |
| Display, with a shared reset for touch | 6 |
| Ethernet | 6 |
| Sensor: two data lines, finger detect, power switch | 4 |
| Clock and touch I2C bus, touch interrupt | 3 |
| USB | 2 |
| Spare serial port for debugging | 2 |
| Buzzer, status LED, case switch, battery level, charger status, start button | 6 |

If one more signal is needed, give up the debug serial port or add an I2C port expander. The final pin map belongs to phases 7 and 8.

**Security of the chip.** ESP-IDF supports [signed start-up, encrypted flash and a signing key that software cannot read][idfsec]. Turn all of these on for every unit sold, with a different key in each.

In June 2026 Espressif published [a weakness in this chip's AES unit][advisory]. An attacker who opens the case and has special equipment can recover a key from it. Espressif rates the overall impact as low, says flash encryption uses a different unit, and has no fix. ESP32-P4, C5, C61 and S31 detect this kind of attack. The ESP32-S3 is still the better choice today because of its stock, price and mature software, on two conditions: no key is shared between terminals, and opening the case is detected.

## Scan storage and how long an outage may last

With 128 bytes for each scan, a 4 MB area holds about 32,700 scans.

| People | Scans a day, at 4 each | Days stored |
| --- | --- | --- |
| 250 | 1,000 | 32 |
| 750 | 3,000 | 10 |

The record size is a design value for phase 7. Each record needs a checksum, because power can fail during a write.

An SD card was rejected: it can be taken out, it is not covered by flash encryption, and its contacts are one more thing to fail.

## Clock

| | DS3231 | RV-3032-C7 |
| --- | --- | --- |
| Accuracy | 2 ppm from 0 to 40 °C, 3.5 ppm from -40 to 85 °C | 2.5 ppm from -40 to 85 °C |
| Worst drift without a network | About 5 seconds a month | About 6.5 seconds a month |
| Supply | 2.3 to 5.5 V | 1.3 to 5.5 V |
| Source | [Analog Devices][ds3231] | [Micro Crystal][rv3032], [price: 5.44 Canadian dollars][rv3032price] |

The development set uses the DS3231 because ready-made boards are easy to get. Buy it from a known shop, because unmarked clones are common.

## Power budget

All on the 3.3 V supply, with everything at its highest at once:

| Part | Current | Basis |
| --- | --- | --- |
| ESP32-S3, Wi-Fi sending | 355 mA | Datasheet |
| W5500 | 132 mA | [WIZnet][w5500io] |
| Display and backlight | 120 mA | *Estimate*, no figure published |
| Sensor | 20 mA | Manual |
| Buzzer | 30 mA | *Estimate* |
| LED and clock | 11 mA | *Estimate* |
| **Total** | **668 mA (2.2 W)** | |

- At 90% regulator efficiency (*estimate*) the input is about 545 mA. The charger limits the input to about 1,050 mA, so charging at up to 300 mA leaves a margin. Supply a 5 V, 2 A adapter with each terminal.
- The TPS63802 delivers 2 A at 3.3 V from as little as 2.3 V, three times the peak.
- The sensor needs less than 50 mV of ripple on its supply, and two seconds off before it is switched on again. Give it its own filter and load switch.
- **Battery, 2,000 mAh:** about 6.5 hours on Wi-Fi only, or 4 hours with Ethernet (*estimate*, using 80% of the battery and a constant backlight).

Sources: [BQ25185][bq], [TPS63802][tps].

## Development sets

Enough for two people to work, or for one set to be tested while the other is changed. They have no battery: power cuts are tested by pulling the plug, and lithium cells are difficult to send by air. The battery circuit is tested on the board from phase 8.

Prices were read on the linked pages between October 2026 and 2 January 2027. Check them again before paying.

| Part | Number | Each | Total |
| --- | --- | --- | --- |
| [ESP32-S3-DevKitC-1-N16R8][devkit] | 2 | $14.70 | $29.40 |
| [Grow R503Pro, **UART version, 3.3 V**][r503shop], with cable | 3 | $17.00 | $51.00 |
| [Waveshare 3.5 inch capacitive touch LCD][lcd] | 2 | $18.39 | $36.78 |
| [DS3231 board][rtcboard] | 2 | $13.95 | $27.90 |
| [W5500 Ethernet board][ethboard] | 1 | $19.95 | $19.95 |
| CR1220 cells, passive buzzers, LEDs, case switches, breadboards, wires, Micro-USB cables | 2 sets | $15.00 (*estimate*) | $30.00 |
| **Parts** | | | **$195.03** |

- That is about 32,200 birr at [165.09 birr to the dollar][rate] on 1 January 2027.
- **Import charges:** one forwarder estimates [50 to 70% of the value][duty] for electronics, which would bring it to $290 to $330 before shipping. Ask customs or the carrier for the real figure.
- **Smallest useful order:** one DevKitC, one R503Pro, one display and one DS3231, about $64. That is enough for the acceptance test.
- The third sensor is for the security tests, which may leave it unusable.
- The maker of the R503Pro quotes up to 15 working days before shipping.
- **In Addis Ababa:** one shop advertises an [ESP32-S3 board for 5,400 birr][jijis3] and a [DY50 optical sensor for 1,900 birr][jijifp]. Ask for the exact ESP32-S3 version, because the page does not say how much memory it has. No local seller of the R503Pro was found.

For comparison, ready-made ZKTeco K40 terminals are [advertised in Ethiopia for 33,000 to 60,000 birr][jijizk], about $200 to $363.

## Rules in Ethiopia to settle before selling

These come from reading the published texts, not from legal advice.

| Subject | What was found | Next step |
| --- | --- | --- |
| Radio approval | The Communications Authority says [equipment that needs approval may not be made, imported or distributed without it][eca], and its list includes short-range devices. The fee for Wi-Fi and Bluetooth modules is [500 birr per model for an organization, 100 for an individual][ecafee]. A consultant reports [FCC or ETSI results are accepted, about 8 weeks, valid 24 months][ibl]. | Ask the Authority whether development boards need it, and whether the module's own certificates are enough for a finished terminal |
| Security agency permit | No fingerprint or attendance device was found on [the INSA list][insa] that was read. That copy is undated, and a [newer list from July 2026][carra] is reported. | Check the current list before the first commercial import |
| Biometric data | Proclamation 1321/2024 treats biometric data as sensitive. It requires [written consent for a stated purpose (article 9) or another listed exception, registration (article 33), and storage of locally collected personal data on a server in Ethiopia (article 22)][dp]. | A lawyer. Article 22 also affects where the Django server may run. |

## Checks on the first development set

1. Capacity and firmware version reported by each sensor.
2. Search time with 100, 500 and 1,500 stored fingerprints.
3. Wrong matches and refused fingers with at least 20 volunteers, including people who do manual work, and with wet and dusty fingers.
4. Real current of the display, the sensor and the whole set.
5. The security tests in [the sensor's security limits](fingerprint-sensor-security.md#tests-to-run).

If check 2 or 3 fails, the sensor choice is reopened before phase 8 starts.

[s3price]: https://nexteverything.io/guides/esp32-s31-vs-esp32-s3-price-availability/
[s3]: https://documentation.espressif.com/esp32-s3-wroom-1_wroom-1u_datasheet_en.pdf
[s3chip]: https://documentation.espressif.com/esp32-s3_datasheet_en.pdf
[idfsec]: https://docs.espressif.com/projects/esp-idf/en/v5.5.2/esp32s3/security/security.html
[advisory]: https://documentation.espressif.com/AR2026-005_Security_Advisory_Concerning_AES_Key_Recovery_Using_Voltage_Fault_Injection_on%20ESP32-S3_EN.pdf
[as608]: https://cdn.shopify.com/s/files/1/0058/3145/8904/files/AS608_Finger_print_Sensor.pdf
[zfm]: https://sites.ualberta.ca/~delliott/ece492/appnotes/2014w/G9_Fingerprint_Sensor/Datasheet.pdf
[r503]: https://robu-prod-media.s3.ap-south-1.amazonaws.com/uploads/2024/08/R503-fingerprint-module-user-manual.pdf
[r503price]: https://www.adafruit.com/products/4651
[r503pro]: https://robu-prod-media.s3.ap-south-1.amazonaws.com/uploads/2024/08/R503Pro-fingerprint-module-user-manual-V1.1.pdf
[r503made]: https://hzgrow.en.made-in-china.com/product/qnWpIxUTajhC/China-Grow-R503PRO-Uart-USB-1500-Capacity-DC3-3V-Fingerprint-Module-Sensor-Scanner.html
[r503shop]: https://zjgrow.com/GROW-R503Pro-UARTUSB-1500-Capacity-Round-RGB-LED-Control-DC33V-Capacitive-Fingerprint-Module-Sensor-Scanner-For-Access-Control-p5042935.html
[zw101]: https://ask.hlktech.com/uploads/20241008/22b605e7d0488792499d5cd721869f0d.pdf
[fpc]: https://www.fpc.com/media/iqtcuoah/spc27317-8-fpc2530-product-specification.pdf
[fpcsup]: https://www.fpc.com/media/p4za3l5q/spc27387-3-fpc2534-allkey-pro-supplement.pdf
[fpcprice]: https://www.sparkfun.com/sparkfun-fingerprint-sensor-fpc2534-qwiic.html
[sfm]: https://supremainc.com/uploadfiles/Modules_Technical_Resources/%5BDHL-SFMSlim-180502-02-EN%5D.pdf
[sfmpage]: https://supremainc.com/embedded-modules/en/modules/sfm-slim.asp
[ds3231]: https://www.analog.com/media/en/knowledge-bundles/ds3231.md
[rv3032]: https://cdn.sparkfun.com/assets/c/d/6/3/1/RV-3032-C7_Datasheet.pdf
[rv3032price]: https://www.digikey.ca/en/products/detail/micro-crystal-ag/RV-3032-C7-32-768KHZ-2-5PPM-TA-QA/16273065
[w5500io]: https://docs.wiznet.io/Product/ioModule/W5500-io
[bq]: https://www.ti.com/lit/ds/symlink/bq25185.pdf
[tps]: https://www.ti.com/lit/ds/symlink/tps63802.pdf
[devkit]: https://www.findchips.com/search/esp32-s3-devkitc-1-n16r8
[lcd]: https://www.waveshare.com/3.5inch-capacitive-touch-lcd.htm
[rtcboard]: https://www.adafruit.com/products/5188
[ethboard]: https://www.adafruit.com/product/6348
[rate]: https://birr.topnotchtechy.com/usd-to-etb
[duty]: https://www.stackry.com/duties-and-taxes/ethiopia
[jijis3]: https://jiji.com.et/kolfe-keranio/computer-hardware/esp32-s3-uno-development-board-zF4fkunjBkxFDrgPPF3GCZRH.html
[jijifp]: https://jiji.com.et/bole/accessories-and-supplies-for-electronics/fingerprint-reader-sensor-x6j4QRig5dMvuW00QKyougqI.html
[jijizk]: https://jiji.com.et/303-biometric-machines
[eca]: https://www.eca.et/services/
[ecafee]: https://eca.et/wp-content/uploads/2024/10/1024-_COMMUNICATIONS_SERVICE_LICENSE_AND_REGULATORY_FEES_DIRECTIVE_NO._1024-2024.pdf
[ibl]: https://ib-lenhardt.com/type-approval/ethiopia
[insa]: https://addis-abeba.diplo.de/blob/2674322/d6f165ad8ec8702dc14111ba2c09357a/insa-equipment-list-data.pdf
[carra]: https://carraglobe.com/import-network-equipment-into-ethiopia/
[dp]: https://eca.et/wp-content/uploads/2024/10/personal_data_protection_proclamation_No_1321_2024.pdf
