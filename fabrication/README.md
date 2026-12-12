# Fabrication

We chose each material by the part's shape, how often students handle it, and how long it takes to build. Flat parts with clear outlines are laser-cut acrylic. The one rounded, hollow part is 3D printed. Parts that only need to look right, or that we kept changing, are cardboard and felt.

![Props from low to high fidelity](../docs/figures/fig5_low_to_high_fidelity.jpg)

| Part | Material and method | Files |
|---|---|---|
| CPR heart | 3 mm red acrylic, laser cut, on a red felt heart over the Qwiic Button | `laser_cut/cpr_heart_acrylic.svg`, `laser_cut/cpr_heart_felt_backing.svg` |
| IV bag | Three layers of 3 mm clear acrylic, laser cut, with a blue "fluid" insert; the rotary encoder's shaft comes through the front panel | `laser_cut/iv_bag_panels.svg` |
| EpiPen trainer | PLA, 3D printed, with the IMU inside and a hot-glued spring; we printed one spare | [Thingiverse model 6740411](https://www.thingiverse.com/thing:6740411) |
| Wound pad | Cardboard base with a skin-colored felt top and a hole over the proximity sensor; students press gauze onto it | Hand cut (no file) |
| Splinter panel | Cardboard panel with copper-tape pads wired to the MPR121, used with tweezers | Hand cut (no file) |
| Lab coat | White felt, hand cut and fitted to Reachy, with a drawn collar, buttons, pocket, and a red cross | Hand cut (no file) |
| Patient | An existing life-sized training mannequin, reused, dressed and masked, on a bed | — |

## Laser-cut files

The SVG files are in millimeters. **Red** hairlines are cuts, and **blue** hairlines are scores or light engravings (the IV bag's fill marks and "IV" label). We redrew these files from photographs of the finished props after the event, so the dimensions are approximate; measure your sensors and stock before cutting.

- **CPR heart:** 80 mm wide. The felt backing heart is 115 mm wide; cut it from felt on the laser or print it at 100% as a template for scissors.
- **IV bag:** three 90 × 140 mm panels (front, spacer frame, back) clamped with four M3 bolts. The spacer frame's pocket holds the blue insert. The front panel has a 7.5 mm hole for the encoder shaft and four 2.7 mm holes for the breakout board; check these against your board before cutting.

`laser_cut/make_svgs.py` regenerates the three files, so you can change any dimension in one place.

## 3D-printed EpiPen

We printed the EpiPen trainer from [Thingiverse model 6740411](https://www.thingiverse.com/thing:6740411) and fitted the print with the LSM6DS3 IMU and a hot-glued spring. We link to the model instead of copying it here, so its author's license and credit stay with the original.

## Hand-made parts

We made the lab coat, the felt heart backing, the wound pad, and the splinter panel by hand, working from reference images rather than drawings, so these parts have no design files. [`photos/`](photos) shows the paper sketch we used to place the stations, the bench prototype, and the finished props at the K-12 event.
