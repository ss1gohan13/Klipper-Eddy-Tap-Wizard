:warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning:

> [!CAUTION]
>
> **Test Branch Notice**
> --- 
> This project is intended to be used with the latest stable release of **mainline Klipper**.
>
> Before installing or running the Eddy Tap Wizard, update Klipper to the latest available release.
>
> Older Klipper versions may be missing Eddy Tap functionality or other required changes used by this project.
>
> The `test` branch contains an installer and is under active testing.
> The installer is intended to handle the supported layouts documented below, but not every real-world Klipper/Eddy configuration has been validated yet.
>
> **Use the automatic installer first.** If it cannot complete your installation, see **Manual Installation / Installer Fallback** below for a configuration-only fallback and optional advanced components.
>
> Before testing installer changes, keep a known-good backup of your printer configuration.


:warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning::warning:

---

# Klipper Eddy Tap Wizard

## 1. Overview

<details>
<summary><strong>What This Project Does</strong></summary>

<br>

Klipper Eddy Tap Wizard provides a guided setup and calibration workflow for native Klipper Eddy current probes.

The goal is to simplify the full Eddy setup process into a structured sequence that walks the user through:

- LDC drive current calibration
- Main Eddy Z / frequency calibration
- Eddy Tap calibration
- Optional thermal compensation
- Saving and restarting between calibration stages
- Reviewing the final setup state

The Wizard is designed around a single native Klipper Eddy probe and a canonical Eddy configuration layout.

</details>

<details>
<summary><strong>Requirements</strong></summary>

<br>

The Wizard expects:

- Current mainline Klipper
- One native `[probe_eddy_current ...]` probe
- `[respond]`
- `[force_move]` with force moves enabled
- `[bed_mesh]`
- `[save_variables]`
- A valid `zero_reference_position` inside `[bed_mesh]`

Example:

```ini
[respond]

[force_move]
enable_force_move: True

[save_variables]
filename: ~/printer_data/config/saved_variables.cfg
```

Your existing `[bed_mesh]` must include:

```ini
zero_reference_position: X, Y
```

The automatic installer validates several of these requirements and can assist with some missing configuration.

At this time, confirm that `[respond]` and `[force_move]` with `enable_force_move: True` are already present before starting the Wizard. The installer currently handles other setup checks such as `zero_reference_position`, `[save_variables]`, and Eddy Tap negative Z travel.

For a manual fallback installation, verify all of these requirements yourself before starting the Wizard.

</details>

<details>
<summary><strong>Minimum Eddy / Tap Configuration — What Must Exist Before Calibration</strong></summary>

<br>


> Official Klipper Eddy Reference
> This guide summarizes the configuration needed by the Wizard, but Klipper’s own Eddy documentation should be treated as the authoritative reference for native Eddy behavior, calibration, and Tap probing:
> https://github.com/Klipper3d/klipper/blob/master/docs/Eddy_Probe.md

This section is intended as a quick reference for users who are manually installing the Wizard, rebuilding an Eddy configuration, or checking why Klipper does not see the probe.

There are three useful stages to think about:

```text
1. Klipper can communicate with the Eddy MCU
                    ↓
2. Klipper can load [probe_eddy_current ...]
                    ↓
3. The probe can be calibrated and then used for METHOD=tap
```

> [!IMPORTANT]
> The examples below show the **minimum pieces that need to exist before calibration**.
>
> Do **not** manually invent saved calibration values such as `reg_drive_current`, the main Eddy `calibrate` data, or `tap_threshold`. Those are produced by Klipper's calibration commands and saved with `SAVE_CONFIG`.

### 1. Eddy MCU Connection

Klipper must first be able to communicate with the MCU that the Eddy sensor is connected to.

A USB-connected Eddy typically uses:

```ini
[mcu eddy]
serial: /dev/serial/by-id/usb-Klipper_rp2040_XXXXXXXX-if00
restart_method: command
```

A CAN-connected Eddy typically uses:

```ini
[mcu eddy]
canbus_uuid: YOUR_CAN_UUID
```

Use **one appropriate transport for your hardware**.

The MCU section does not have to be named `eddy`, but the name used by the probe's `i2c_mcu:` setting must match the MCU section name.

For example:

```ini
[mcu my_eddy]
serial: /dev/serial/by-id/usb-Klipper_rp2040_XXXXXXXX-if00

[probe_eddy_current eddy]
i2c_mcu: my_eddy
```

### 2. Minimum Native Eddy Probe Section

Current mainline Klipper requires a native:

```ini
[probe_eddy_current <name>]
```

section.

A typical BTT Eddy configuration used by this project looks like:

```ini
[probe_eddy_current eddy]
sensor_type: ldc1612
descend_z: 0.5
x_offset: YOUR_X_OFFSET
y_offset: YOUR_Y_OFFSET
i2c_mcu: eddy
i2c_bus: i2c0f
```

What these fields mean:

| Setting | Purpose |
| --- | --- |
| `sensor_type: ldc1612` | Required by Klipper for an LDC1612-based Eddy probe. |
| `descend_z` | Required by current Klipper. This is the nominal descent/contact distance used by normal Eddy probing. Klipper currently recommends `descend_z: 0.5` as the normal starting value. |
| `x_offset` / `y_offset` | Physical X/Y distance between the probe and nozzle. Estimate them if necessary, then refine them later. |
| `i2c_mcu` | MCU that owns the Eddy sensor's I2C connection. It must match an active `[mcu ...]` section. |
| `i2c_bus` | Hardware I2C bus used by the sensor. The project template uses `i2c0f` for the supported BTT Eddy configuration. Other hardware may use a different valid I2C definition. |

> [!NOTE]
> The probe does **not** have to be named `eddy`.
>
> The Wizard automatically searches for one active native `[probe_eddy_current ...]` section and uses that probe name.
>
> The Wizard intentionally stops if more than one native Eddy probe is active.

Current Klipper renamed the old Eddy `z_offset` configuration option to:

```ini
descend_z
```

Do not use the old `z_offset` name as the initial Eddy descent setting in a new configuration.

### 3. Requirements Used by the Wizard

The Eddy hardware section alone is not enough for the full Wizard workflow.

The Wizard also expects:

```ini
[respond]

[force_move]
enable_force_move: True
```

and exactly one active:

```ini
[save_variables]
filename: ~/printer_data/config/saved_variables.cfg
```

The Wizard also requires an active `[bed_mesh]` section containing:

```ini
zero_reference_position: X, Y
```

Example:

```ini
[bed_mesh]
# Keep your normal printer-specific mesh settings here.
zero_reference_position: 150, 150
```

Use coordinates that are valid for **your printer**.

The Wizard uses the configured `zero_reference_position` as its calibration reference location.

### 4. Z Travel Required for Eddy Tap

Native Klipper Tap probing must be able to command the nozzle slightly below the printer's nominal Z=0 plane.

For a typical Cartesian/CoreXY printer this is commonly configured in the existing `[stepper_z]` section as:

```ini
[stepper_z]
# Your existing stepper_z settings remain here.
position_min: -1
```

Do **not** create a second `[stepper_z]` section.

Add or adjust `position_min` inside the printer's existing Z configuration.

Some kinematics use a different equivalent minimum-Z setting. The goal is the same: Klipper must be allowed to move low enough for the nozzle to make controlled bed contact during `METHOD=tap`.

> [!WARNING]
> Negative Z travel is intentional for Tap calibration, but it also permits commanded motion below nominal Z=0.
>
> Verify the printer can mechanically make nozzle-to-bed contact safely and remain near the printer during initial Tap calibration.

### 5. Values Created by Calibration — Do Not Pre-Fill Them

A fresh Eddy configuration is **not expected** to already contain all of its final calibration values.

The calibration process creates them in stages.

#### LDC Drive Current

The Wizard runs Klipper's:

```text
LDC_CALIBRATE_DRIVE_CURRENT
```

The result is saved with:

```text
SAVE_CONFIG
```

This produces the Eddy drive-current calibration value (`reg_drive_current` in the saved configuration).

#### Main Eddy Height / Frequency Calibration

The Wizard runs:

```text
PROBE_EDDY_CURRENT_CALIBRATE
```

The result is saved with:

```text
SAVE_CONFIG
```

This creates the main Eddy height/frequency calibration data (`calibrate` in the saved configuration).

#### Eddy Tap Threshold

Tap probing is not enabled until a valid `tap_threshold` has been determined.

The Wizard runs Klipper's Tap calibration sequence:

```text
PROBE_EDDY_CURRENT_TAP_CALIBRATE TAP=guess
PROBE_EDDY_CURRENT_TAP_CALIBRATE TAP=refine
PROBE_EDDY_CURRENT_TAP_CALIBRATE TAP=verify
```

After a successful calibration and `SAVE_CONFIG`, Klipper stores:

```text
tap_threshold
```

Once `tap_threshold` exists, native commands using:

```text
METHOD=tap
```

can use the saved threshold.

#### Tap Z Offset

`tap_z_offset` is not required to begin the first Tap calibration.

Its default is zero.

If first-layer tuning or Z babystepping later shows that a persistent Tap offset is needed, the project provides:

```text
_SAVE_EDDY_TAP_OFFSET
```

which uses Klipper's:

```text
Z_OFFSET_APPLY_PROBE METHOD=tap
```

### 6. Thermal Compensation Is Optional for Basic Eddy / Tap

A matching `[temperature_probe ...]` is **not required just to load the Eddy probe or perform normal Eddy Tap calibration**.

Thermal compensation is an additional feature for hardware that provides usable probe temperature sensing.

When used, the temperature-probe name must match the native Eddy probe name.

Example:

```ini
[probe_eddy_current eddy]
# Eddy probe configuration...

[temperature_probe eddy]
sensor_type: Generic 3950
sensor_pin: eddy:gpio26
# Additional thermal calibration settings...
```

The important part is the matching name:

```text
probe_eddy_current eddy
temperature_probe eddy
```

If no matching temperature probe exists, the Wizard can still perform the non-thermal Eddy calibration stages.

### 7. Minimum Pre-Calibration Example

The following is an **example structure**, not a complete printer configuration:

```ini
[mcu eddy]
serial: /dev/serial/by-id/usb-Klipper_rp2040_XXXXXXXX-if00
restart_method: command

[probe_eddy_current eddy]
sensor_type: ldc1612
descend_z: 0.5
x_offset: YOUR_X_OFFSET
y_offset: YOUR_Y_OFFSET
i2c_mcu: eddy
i2c_bus: i2c0f

[respond]

[force_move]
enable_force_move: True

[save_variables]
filename: ~/printer_data/config/saved_variables.cfg

[bed_mesh]
# Keep the rest of your real bed_mesh settings.
zero_reference_position: YOUR_X, YOUR_Y
```

Your existing Z section must also permit the negative travel needed by Tap, for example:

```ini
[stepper_z]
# Keep the rest of your real stepper_z settings.
position_min: -1
```

> [!CAUTION]
> Do **not** paste the example above over existing `[bed_mesh]`, `[stepper_z]`, `[save_variables]`, or MCU sections if those sections already exist.
>
> Klipper configuration sections must remain unique. Merge the required settings into the existing sections instead of creating duplicates.

### 8. What a Fresh Config Should Look Like Before Running the Wizard

Before running:

```text
EDDY_TAP_SETUP
```

it is normal for a fresh configuration to have:

```text
✓ Eddy MCU connection
✓ [probe_eddy_current ...]
✓ sensor_type
✓ descend_z
✓ valid I2C connection
✓ probe X/Y offsets
✓ [respond]
✓ [force_move]
✓ one [save_variables]
✓ [bed_mesh] with zero_reference_position
✓ enough negative Z travel for Tap

NOT YET REQUIRED:
- reg_drive_current
- main Eddy calibrate data
- tap_threshold
- custom tap_z_offset
- thermal drift calibration
```

Those missing calibration values are exactly what the Wizard is intended to create.

### 9. Calibration Order

For a fresh Eddy configuration, the expected progression is:

```text
Eddy MCU / probe loads successfully
          ↓
LDC drive-current calibration
          ↓
SAVE_CONFIG / restart
          ↓
Main Eddy Z / frequency calibration
          ↓
SAVE_CONFIG / restart
          ↓
Eddy Tap threshold calibration
          ↓
SAVE_CONFIG / restart
          ↓
Optional thermal compensation
          ↓
Setup complete
```

The Wizard handles this progression through:

```text
EDDY_TAP_SETUP
```

For upstream details, see:

- [Klipper Eddy Current Inductive Probe documentation](https://www.klipper3d.org/Eddy_Probe.html)
- [Klipper Configuration Reference — probe_eddy_current](https://www.klipper3d.org/Config_Reference.html#probe_eddy_current)

</details>

<details>
<summary><strong>Supported Configurations</strong></summary>

<br>

The installer is designed to support:

- Fresh native Klipper Eddy installations
- USB-connected Eddy probes
- CAN-connected Eddy probes
- Existing native Klipper Eddy configurations
- Existing dedicated `eddy.cfg` files
- Existing canonical `config/eddy/` Wizard layouts

The installer detects the currently active Klipper configuration tree before making changes.

</details>

<details>
<summary><strong>Important Limitations</strong></summary>

<br>

The Wizard expects exactly one active native Eddy probe.

Conflicting or ambiguous probe configurations may require manual cleanup before installation can continue.

Examples include:

- Multiple active native Eddy probes
- Active Eddy-NG configurations
- Native Eddy and Eddy-NG active at the same time
- Unsupported legacy helper configurations that cannot be safely converted automatically

The **manual fallback does not convert Eddy-NG or BTT/Rappetor configurations into native Klipper Eddy**.

</details>

---

## 2. Installation & Management

<details>
<summary><strong>Automatic Installation — Recommended</strong></summary>
<br>

### Download / Clone the Wizard

Before running the installer, download the Klipper Eddy Tap Wizard repository.

The automatic installer is currently available on the `test` branch. Clone the repository with:

```bash
cd ~
git clone --branch test https://github.com/ss1gohan13/Klipper-Eddy-Tap-Wizard.git
```

Then enter the project directory:

```bash
cd ~/Klipper-Eddy-Tap-Wizard
```

You can verify that the `test` branch is checked out with:

```bash
git branch --show-current
```

The output should be:

```text
test
```

The repository contains the installer along with the Wizard configuration files, macros, templates, scripts, and Klipper support files used during installation.

### Run the Installer

Run the installer from the project directory:

```bash
./install.sh
```

The current `test` installer menu provides:

```text
1) Install / Repair
2) Update Eddy Wizard
3) Uninstall Wizard Only
4) Full Eddy Uninstall
5) Detect only
6) Exit
```

**Preview the changes first** from a checkout of the test branch.

```bash
./install.sh --preview
```

Preview uses the same questions and checks as Install / Repair. It summarizes changes, including any customized macros the Wizard would replace. For a line-by-line configuration diff, run `bash install.sh --preview --diff`. Both preview modes leave the printer files untouched and never restart Klipper. Use `--detect-only` for discovery alone.

For an interactive installation, select **Install / Repair**. Choose your machine layout, review the detected hardware and enter missing values. Type `cancel` at a setup question to stop. At the final plan, Enter declines the installation. Explicit `--yes` skips confirmation for fully specified configurations unless a customized macro requires review. It cannot guess missing hardware or coordinates.

After approval, the installer backs up changed files, installs the support files, centralizes applicable sections, and checks the active includes and sections again. If a write or final verification fails, it attempts to restore the previous files automatically.

When an interactive install or update changes configuration or Python files, the installer offers **FIRMWARE_RESTART** after verification. Confirm only when the printer is idle and safe to reset. The installer checks local Moonraker at `127.0.0.1:7125` for the matching printer configuration and idle status before requesting a restart. Wait for Klipper to show **Ready** before running `EDDY_TAP_SETUP`.

Enter skips the restart. Preview, unchanged installations and unattended `--yes` runs never send it. If skipped or Moonraker is unavailable, run `FIRMWARE_RESTART` in the printer console when idle. If the request timed out, check printer status before retrying. Restart problems leave the verified configuration in place.

> [!IMPORTANT]
> Confirm `[respond]`, `[force_move]` with `enable_force_move: True`, Z travel and physical clearances before calibration. The installer leaves stepper settings and travel limits unchanged. Its offline checks cannot establish that a printer can physically reach every point.

<details>
<summary>↳ <strong>Fresh Installation</strong></summary>

<br>

For a fresh Eddy setup, the installer prompts for the information it cannot safely determine automatically.

- Select USB, CAN, or Coil on an existing MCU. For an existing toolboard, specify a hardware bus or software I2C pins. A single compatible inactive Coil setup can supply defaults after confirmation.
- Confirm the probe offsets before selecting mesh boundaries. For Cartesian, CoreXY and CoreXZ configurations the installer displays travel, including negative minima. Mesh points are probe coordinates. The nozzle must reach each point minus the offset. Use the actual bed edges and avoid clips.
- New rectangular meshes use the template defaults with optional rapid-scan overshoot. Its maximum is the smaller remaining X clearance. Declining leaves it commented out. Existing round meshes require a manual reach check.
- If the mesh lacks a zero reference, enter the nozzle X and Y coordinates at the physical center of the bed. Use the coordinates directly without adding probe offsets. Both the nozzle and probe must be able to reach that point. Preserve existing homing or choose a method if needed. Review any generated override before use.
- New optional sections require the appropriate hardware and coordinates. Z tilt needs independent drivers. Quad gantry leveling is offered for four Z steppers on a moving gantry. The installer also offers bed screws and probe-assisted screw adjustment.

The generated user-owned Eddy configuration is placed at:

```text
~/printer_data/config/eddy/eddy.cfg
```

> [!NOTE]
> Fresh configuration generation uses the hardware layout represented by the bundled `eddy.cfg.template`.
>
> The current template is intended for the supported BTT Eddy-style native Klipper layout and includes values such as `sensor_type: ldc1612`, `i2c_bus: i2c0f`, and the optional `eddy:gpio26` temperature input.
>
> Existing native Klipper Eddy configurations may use different MCU, I2C, or temperature-sensor settings. When an existing native configuration is detected, the installer attempts to preserve the user's working hardware configuration rather than replacing those values.

</details>

<details>
<summary>↳ <strong>Existing Native Eddy Installation</strong></summary>

<br>

The installer uses the template layout and preserves the active native probe name, offsets, hardware options, mesh, homing and leveling settings. It comments out migrated originals and redundant direct includes. See [Configuration Migration](#configuration-migration) for details.

</details>

</details>

<details>
<summary><strong>Manual Installation / Installer Fallback</strong></summary>

<br>

> [!IMPORTANT]
> **The manual fallback assumes you already have a working native Klipper Eddy configuration.**
>
> You should already have a valid `[mcu ...]`, `[probe_eddy_current ...]`, `[bed_mesh]`, and any applicable Eddy temperature configuration.
>
> **Leave that working native Eddy hardware configuration where it already is.** The manual fallback does not require moving it into the Wizard directory.
>
> Do **not** download `eddy.cfg.template`, rename it to `eddy.cfg`, and activate it without editing it. The template contains installer placeholders such as `{{EDDY_SERIAL}}`, `{{X_OFFSET}}`, `{{Y_OFFSET}}`, and printer-specific geometry values.

The manual fallback is useful when:

- `install.sh` stops on a layout the test installer does not yet recognize
- You already have native Eddy working and only want the Wizard macros/setup workflow
- You want to test the Wizard independently of the installer
- You prefer to place the configuration files yourself

### What the Core Manual Install Provides

The **Core Manual Install** adds:

```text
eddy_macros.cfg
eddy_setup_wizard.cfg
```

This is enough to add the main guided Wizard and worker macros around an existing working native Eddy configuration.

The following features require additional files and are covered separately under **Optional Full-Feature Manual Components**:

- `EDDY_CLEAR_CALIBRATION`
- `gcode_shell_command.py`

### Before You Begin

Back up your printer configuration.

From SSH:

```bash
cp -a ~/printer_data/config ~/printer_data/config_backup_before_eddy_wizard
```

Or download/copy your configuration folder using your normal Mainsail, Fluidd, SFTP, or backup workflow.

### Files Needed for the Core Manual Install

Download these files from the **test branch**:

```text
printer_data/config/eddy_macros.cfg
printer_data/config/eddy_setup_wizard.cfg
```

They should ultimately be placed here:

```text
~/printer_data/config/eddy/
├── eddy.cfg
├── eddy_macros.cfg
└── eddy_setup_wizard.cfg
```

For the Core Manual Install, `eddy.cfg` is a small **Wizard wrapper**. Create it with:

```ini
[include eddy_setup_wizard.cfg]
[include eddy_macros.cfg]
```

Your existing working native Eddy hardware configuration can remain in its current active file.

The Wizard searches the active Klipper configuration for one native `[probe_eddy_current ...]` section, so the probe does not need to physically live inside `eddy/eddy.cfg`.

> [!NOTE]
> Advanced users may reorganize a dedicated native Eddy configuration into `eddy/eddy.cfg` if desired, but relocation is **not required** for the manual fallback.

---

### Transfer Method 1 — Mainsail / Fluidd Web Interface

This is usually the easiest method.

1. Open your printer's Mainsail or Fluidd web interface.
2. Open the **Machine** / **Configuration Files** area.
3. Inside your Klipper config directory, create a folder named:

```text
eddy
```

4. Download the following files from this repository's `test` branch to your computer:

```text
printer_data/config/eddy_macros.cfg
printer_data/config/eddy_setup_wizard.cfg
```

5. Drag and drop or upload both files into the new `eddy` folder.
6. Inside the `eddy` folder, create a new file named:

```text
eddy.cfg
```

7. Put the following in `eddy.cfg`:

```ini
[include eddy_setup_wizard.cfg]
[include eddy_macros.cfg]
```

8. Leave your existing working native Eddy hardware configuration active where it already is.
9. Edit `printer.cfg` and add:

```ini
[include eddy/eddy.cfg]
```

10. Confirm that the active config tree still contains exactly one `[probe_eddy_current ...]` section.
11. Save the files and restart Klipper.

---

### Transfer Method 2 — SFTP

You may use an SFTP client such as WinSCP, FileZilla, Cyberduck, or another SSH/SFTP-capable file manager.

1. Connect to the printer's Linux host using the same hostname/IP and SSH credentials you normally use.
2. Navigate to:

```text
~/printer_data/config/
```

3. Create:

```text
eddy/
```

4. Upload:

```text
eddy_macros.cfg
eddy_setup_wizard.cfg
```

into:

```text
~/printer_data/config/eddy/
```

5. Create:

```text
~/printer_data/config/eddy/eddy.cfg
```

6. Add to `eddy.cfg`:

```ini
[include eddy_setup_wizard.cfg]
[include eddy_macros.cfg]
```

7. Leave the existing native Eddy hardware configuration in its current working location.
8. Add to `printer.cfg`:

```ini
[include eddy/eddy.cfg]
```

9. Confirm that the active config tree contains exactly one `[probe_eddy_current ...]` section.
10. Restart Klipper.

---

### Transfer Method 3 — SSH / Terminal / PuTTY

This method works from:

- Linux terminal
- macOS Terminal
- Windows PowerShell with OpenSSH
- Windows Terminal
- PuTTY / KiTTY
- Any normal SSH client

Clone the `test` branch on the Klipper host:

```bash
cd ~
git clone -b test https://github.com/ss1gohan13/Klipper-Eddy-Tap-Wizard.git
```

If the repository is already cloned:

```bash
cd ~/Klipper-Eddy-Tap-Wizard
git switch test
git pull --ff-only
```

Create the canonical directory:

```bash
mkdir -p ~/printer_data/config/eddy
```

Copy the Wizard configuration files:

```bash
cp ~/Klipper-Eddy-Tap-Wizard/printer_data/config/eddy_macros.cfg \
   ~/printer_data/config/eddy/

cp ~/Klipper-Eddy-Tap-Wizard/printer_data/config/eddy_setup_wizard.cfg \
   ~/printer_data/config/eddy/
```

Create the Wizard wrapper:

```bash
nano ~/printer_data/config/eddy/eddy.cfg
```

Add:

```ini
[include eddy_setup_wizard.cfg]
[include eddy_macros.cfg]
```

Leave the existing working native Eddy hardware configuration in its current active file.

Edit `printer.cfg`:

```bash
nano ~/printer_data/config/printer.cfg
```

Add:

```ini
[include eddy/eddy.cfg]
```

Before restarting, confirm the active config tree contains exactly one `[probe_eddy_current ...]` section.

Then restart Klipper:

```bash
sudo systemctl restart klipper
```

---

### Transfer Method 4 — SCP From PowerShell / Terminal

If the files are already downloaded on another computer, `scp` can upload them directly.

First create the destination directory:

```bash
ssh USER@PRINTER_IP "mkdir -p ~/printer_data/config/eddy"
```

Then upload the Wizard files from Windows PowerShell, Linux, or macOS:

```bash
scp eddy_macros.cfg USER@PRINTER_IP:~/printer_data/config/eddy/
scp eddy_setup_wizard.cfg USER@PRINTER_IP:~/printer_data/config/eddy/
```

Replace:

```text
USER
PRINTER_IP
```

with the actual SSH username and printer hostname/IP.

Then SSH into the printer and create:

```text
~/printer_data/config/eddy/eddy.cfg
```

containing:

```ini
[include eddy_setup_wizard.cfg]
[include eddy_macros.cfg]
```

Leave your existing native Eddy hardware configuration in its current working location, add `[include eddy/eddy.cfg]` to `printer.cfg`, and confirm there is exactly one active `[probe_eddy_current ...]` section before restarting Klipper.

---

### Core Manual Configuration Checklist

Before using this checklist, review **Minimum Eddy / Tap Configuration — What Must Exist Before Calibration** in the Overview section above.

That section separates the settings that must already exist from the values that Klipper and the Wizard intentionally generate during calibration.

Your final active layout should look like:

```text
~/printer_data/config/
├── printer.cfg
└── eddy/
    ├── eddy.cfg
    ├── eddy_macros.cfg
    └── eddy_setup_wizard.cfg
```

`printer.cfg`:

```ini
[include eddy/eddy.cfg]
```

`eddy/eddy.cfg`:

```ini
[include eddy_setup_wizard.cfg]
[include eddy_macros.cfg]
```

Your existing `[mcu ...]`, `[probe_eddy_current ...]`, and related native Eddy hardware configuration may remain in its original active file.

Verify that the active config tree contains exactly one:

```ini
[probe_eddy_current <name>]
```

Verify that `[bed_mesh]` contains:

```ini
zero_reference_position: X, Y
```

Verify exactly one active:

```ini
[save_variables]
```

and confirm:

```ini
[respond]

[force_move]
enable_force_move: True
```

are available.

---

### Verify the Core Manual Install

Restart Klipper and confirm that these commands are recognized:

```text
EDDY_TAP_SETUP
_EDDY_LDC_PREP
_EDDY_LDC_CALIBRATE
_EDDY_CURRENT_PREP
_EDDY_CURRENT_CALIBRATE
_EDDY_TAP_CALIBRATE
```

If Klipper reports a duplicate config section, do **not** delete random sections.

Check whether the original Eddy configuration is still included elsewhere in the active configuration tree.

If Klipper reports an unknown Wizard command, verify:

```ini
[include eddy_setup_wizard.cfg]
[include eddy_macros.cfg]
```

are active through `eddy/eddy.cfg`.

---

### Optional Full-Feature Manual Components

> [!CAUTION]
> These steps modify or depend on files outside the normal printer config directory.
>
> The automatic installer performs ownership checks and backups before touching these files. A manual installation cannot reproduce all of those installer safety checks automatically.
>
> If the **Core Manual Install** is sufficient for what you are testing, stop there.

#### A. `EDDY_CLEAR_CALIBRATION`

`EDDY_CLEAR_CALIBRATION` requires all of the following:

```text
eddy_clear_calibration.cfg
scripts/clear_eddy_calibration.py
gcode_shell_command.py
```

The repository contains:

```text
printer_data/config/templates/eddy_clear_calibration.cfg.template
```

Do **not** use the template unchanged.

It contains:

```text
__EDDY_CLEAR_SCRIPT__
```

which must be replaced with the real path to `clear_eddy_calibration.py`.

If the repository is cloned at:

```text
~/Klipper-Eddy-Tap-Wizard/
```

a practical manual path is:

```text
/home/<USER>/Klipper-Eddy-Tap-Wizard/scripts/clear_eddy_calibration.py
```

Replace `<USER>` with the Linux username used on the Klipper host.

Create the real config from the template:

```bash
cp ~/Klipper-Eddy-Tap-Wizard/printer_data/config/templates/eddy_clear_calibration.cfg.template \
   ~/printer_data/config/eddy/eddy_clear_calibration.cfg
```

Then edit:

```bash
nano ~/printer_data/config/eddy/eddy_clear_calibration.cfg
```

Replace:

```text
__EDDY_CLEAR_SCRIPT__
```

with the full absolute path to:

```text
~/Klipper-Eddy-Tap-Wizard/scripts/clear_eddy_calibration.py
```

For example:

```text
/home/pi/Klipper-Eddy-Tap-Wizard/scripts/clear_eddy_calibration.py
```

Add this include to `eddy/eddy.cfg`:

```ini
[include eddy_clear_calibration.cfg]
```

#### B. `gcode_shell_command.py`

First check whether it already exists:

```bash
ls -l ~/klipper/klippy/extras/gcode_shell_command.py
```

If another project already provides it, do not blindly overwrite it.

If it is missing, the repository copy is located at:

```text
Klipper-Eddy-Tap-Wizard/klipper/klippy/extras/gcode_shell_command.py
```

Back up the Klipper extras directory/file as appropriate, then copy:

```bash
cp ~/Klipper-Eddy-Tap-Wizard/klipper/klippy/extras/gcode_shell_command.py \
   ~/klipper/klippy/extras/gcode_shell_command.py
```

Restart Klipper after installing the Python extra.

#### C. Tap Thermal Calibration

This branch uses the installed Klipper temperature probe module. Automatic thermal samples require support for [MANUAL_METHOD=tap](https://www.klipper3d.org/Eddy_Probe.html#automating-thermal-drift-calibration-with-tap). Klipper [changed the thermal calibration parameter on September 15, 2026](https://www.klipper3d.org/Config_Changes.html). Normal probe commands still use `METHOD=tap`.

### Manual Install Does Not Perform Installer Safety Checks

A manual fallback bypasses several protections provided by `install.sh`, including:

- Automatic active-config-tree discovery
- Unsupported-layout classification
- Duplicate-section checks
- Automatic backups for every managed change
- Ownership hashing for managed files
- Automatic negative Z travel validation
- Automatic final installation verification

Use the manual path deliberately and keep backups.

</details>

<details>
<summary><strong>Update</strong></summary>

<br>

Run:

```bash
./install.sh --update
```

or select:

```text
2) Update Eddy Wizard
```

from the installer menu.

The updater performs a fast-forward Git update of the currently checked-out branch and then reruns the installer. A standalone `git pull` updates only the checkout. Use `bash install.sh --update` to refresh the installed copies. For a ZIP installation, replace the checkout with the new release and run Install / Repair.

User-owned `eddy.cfg` content is preserved during normal updates.

</details>

<details>
<summary><strong>Uninstallation</strong></summary>

<br>

The current test installer provides two uninstall paths.

### Uninstall Wizard Only

Run:

```bash
./install.sh --uninstall
```

or:

```bash
./install.sh --uninstall-wizard
```

or select:

```text
3) Uninstall Wizard Only
```

This removes Wizard integration while preserving the native Eddy configuration and saved calibration.

### Full Eddy Uninstall

Run:

```bash
./install.sh --uninstall-all
```

or select:

```text
4) Full Eddy Uninstall
```

This is intended to completely remove the canonical Eddy configuration.

Before making changes, the installer preflights the current `eddy.cfg`, checks for unknown sections and duplicate restorable sections, and creates backups.

Portable printer sections stored in `eddy.cfg` may be restored to `printer.cfg`.

Klipper is **not restarted automatically** after a Full Eddy Uninstall because Eddy may have been used as the printer's Z probe/endstop.

Configure a replacement probe or physical Z endstop before restarting Klipper when applicable.

</details>

<details>
<summary><strong>Detect Only</strong></summary>

<br>

Run:

```bash
./install.sh --detect-only
```

or select:

```text
5) Detect only
```

from the installer menu.

Detect-only mode inspects the configuration without modifying it.

It reports:

- Active configuration files
- Configuration files analyzed
- Historical backups ignored
- Active native Eddy probes
- Active Eddy-NG probes
- Inactive Eddy migration candidates
- Final Eddy classification

</details>

---

## 3. Using the Wizard

<details>
<summary><strong>Dashboard and Renamed Commands</strong></summary>

<br>

The Wizard has two dashboard buttons, `EDDY_TAP_SETUP` and `EDDY_CLEAR_CALIBRATION`. All other Wizard macros start with an underscore and remain callable from the console. Install / Repair backs up active files and updates direct calls, including both the macro name and any references in Wizard prompts. Review the plan before applying. Check slicer start and end G-code, other external scripts, and dynamically generated commands separately.

The installer looks for Fluidd and Mainsail settings through local Moonraker on port 7125. When the printer configuration matches, it creates or reuses the Eddy category in Fluidd and the Eddy group in Mainsail. It saves the original macro settings with the configuration backups before applying changes. Preview only reads these settings. If a dashboard is missing or unavailable, open it and rerun Install / Repair after resolving connectivity or access issues.

After a firmware restart, refresh the dashboard. Mainsail Simple mode still displays both buttons in the regular macro panel. To display groups, select **Settings → Macros → Expert**. Changing modes can hide ungrouped macros, so the installer leaves your current mode alone.

| Previous command | Current command |
| --- | --- |
| EDDY_SETUP | EDDY_TAP_SETUP |
| EDDY_TEMP_CALIBRATE | _EDDY_TEMP_CALIBRATE |
| SET_Z_FROM_PROBE | _SET_Z_FROM_PROBE |
| SAVE_EDDY_TAP_OFFSET | _SAVE_EDDY_TAP_OFFSET |

After LDC, Z and Tap calibration are saved, open `EDDY_TAP_SETUP` to choose a single stage. You can revisit LDC drive current, Z height, Tap threshold or the Tap offset. A matching temperature probe adds thermal calibration. Selecting a stage opens its instructions or confirmation. There is no need to clear all results first. The separate Clear Calibration button still requires confirmation.

All other previously visible calibration helpers now take a leading underscore. Existing print macros that call these helpers depend on the Wizard. Review those calls before uninstalling.

</details>

<details>
<summary><strong>Starting the Wizard</strong></summary>

<br>

After installation, start the guided setup from the Klipper console with:

```gcode
EDDY_TAP_SETUP
```

If no thermal target is supplied, the Wizard defaults to **80°C**. The target can be adjusted from the Wizard before thermal calibration begins.

To begin the Wizard with a specific starting target:

```gcode
EDDY_TAP_SETUP TARGET=<temperature>
```

Example:

```gcode
EDDY_TAP_SETUP TARGET=60
```

</details>

<details>
<summary><strong>Calibration Workflow</strong></summary>

<br>

The Wizard guides the user through the required Eddy calibration stages in sequence.

<details>
<summary>↳ <strong>1. LDC Drive Current Calibration</strong></summary>

<br>

This stage prepares and calibrates the Eddy probe's LDC drive current.

Relevant commands include:

```gcode
_EDDY_LDC_PREP
_EDDY_LDC_CALIBRATE
```

The Wizard prompts the user through the required positioning and calibration process.

</details>

<details>
<summary>↳ <strong>2. Main Eddy Z / Frequency Calibration</strong></summary>

<br>

This stage performs the main native Klipper Eddy calibration.

Relevant commands include:

```gcode
_EDDY_CURRENT_PREP
_EDDY_CURRENT_CALIBRATE
```

This establishes the relationship between probe frequency and Z position.

</details>

<details>
<summary>↳ <strong>3. Eddy Tap Calibration</strong></summary>

<br>

This stage calibrates Eddy Tap behavior.

Relevant command:

```gcode
_EDDY_TAP_CALIBRATE
```

The resulting Tap calibration is used for contact-based Z probing.

</details>

<details>
<summary>↳ <strong>4. Thermal Compensation</strong></summary>

<br>

Thermal compensation is optional and depends on the probe hardware and temperature sensing available in the installation.

The standalone macro defaults to a coil temperature of **80°C**, just like a new guided session. Supply `TARGET` to override it. Choose the maximum attainable Eddy coil temperature for your machine. The second example assumes the coil can reach 70°C.

```gcode
_EDDY_TEMP_CALIBRATE
_EDDY_TEMP_CALIBRATE TARGET=70
```

The guided `EDDY_TAP_SETUP` workflow offers an adjustable coil target starting at 80°C for a new session. Start cold with a clean nozzle and the nozzle and probe coil both over the bed. The Wizard requests an automatic tap for each thermal sample. If a manual height prompt appears during this stage, abort and verify the installed Klipper and Wizard versions. Force Next Sample is only available during an active thermal calibration.

> [!NOTE]
> If a matching `[temperature_probe <name>]` is added **after** the main Eddy Z calibration was performed, rerun `_EDDY_CURRENT_CALIBRATE` and `SAVE_CONFIG` before thermal calibration. Klipper must record `calibration_temp` for the matching temperature probe before `_EDDY_TEMP_CALIBRATE` can proceed.

The Wizard guides the user through the thermal calibration process when applicable.

</details>

</details>

<details>
<summary><strong>Saving Calibration</strong></summary>

<br>

The Wizard uses Klipper's normal configuration save and restart flow.

When instructed, run:

```gcode
SAVE_CONFIG
```

After Klipper restarts, continue with the next Wizard step.

Tap offset saving is handled with:

```gcode
_SAVE_EDDY_TAP_OFFSET
SAVE_CONFIG
```

`_SAVE_EDDY_TAP_OFFSET` applies the current Tap Z offset to Klipper's pending configuration. `SAVE_CONFIG` then writes that value permanently and restarts Klipper.

</details>

<details>
<summary><strong>Clearing or Re-running Calibration</strong></summary>

<br>

When the clear-calibration support files are installed, calibration can be cleared with:

```gcode
EDDY_CLEAR_CALIBRATION
```

Individual setup stages can also be rerun directly using the corresponding Wizard commands.

This is useful when only one calibration stage needs to be repeated instead of restarting the entire process.

</details>

---

## 4. Configuration

<details>
<summary><strong>Canonical Directory Layout</strong></summary>

<br>

The Wizard uses one canonical configuration layout:

```text
~/printer_data/config/eddy/
├── eddy.cfg
├── eddy_macros.cfg
├── eddy_setup_wizard.cfg
└── eddy_clear_calibration.cfg
```

`printer.cfg` should activate the configuration with:

```ini
[include eddy/eddy.cfg]
```

Inside `eddy/eddy.cfg`, the full Wizard installation uses:

```ini
[include eddy_setup_wizard.cfg]
[include eddy_macros.cfg]
[include eddy_clear_calibration.cfg]
```

A Core Manual Install may omit `eddy_clear_calibration.cfg` until the optional clear-calibration helper is installed.

</details>

<details>
<summary><strong>Eddy Configuration</strong></summary>

<br>

<details>
<summary>↳ <strong>MCU Configuration</strong></summary>

<br>

Eddy baseline configuration found on klipper website: https://github.com/Klipper3d/klipper/blob/master/docs/Config_Reference.md#probe_eddy_current

The Eddy MCU may be connected by USB or CAN.

The installer collects the required connection information during fresh installation.

Typical USB configurations use a serial path.

Typical CAN configurations use a CAN UUID.

</details>

<details>
<summary>↳ <strong>Probe Configuration</strong></summary>

<br>

The native Klipper Eddy probe uses:

```ini
[probe_eddy_current <name>]
```

The default Wizard-generated probe name is typically:

```ini
[probe_eddy_current eddy]
```

Probe X and Y offsets are collected during fresh installation.

Existing native configurations should be preserved whenever possible.

</details>

<details>
<summary>↳ <strong>Temperature Configuration</strong></summary>

<br>

Temperature support may use:

```ini
[temperature_sensor eddy]
```

and:

```ini
[temperature_probe eddy]
```

Thermal compensation requires compatible temperature sensing hardware.

</details>

</details>

<details>
<summary><strong>Bed Mesh & Zero Reference</strong></summary>

<br>

The Wizard requires an active `[bed_mesh]` section with:

```ini
zero_reference_position: X, Y
```

If `[bed_mesh]` already exists, the installer preserves the existing section.

If `zero_reference_position` is missing, the installer prompts for it and offers to add it.

If no active `[bed_mesh]` exists during a fresh installation, the installer can generate a minimal bed mesh configuration using the supplied printer geometry.

</details>

<details>
<summary><strong>Optional Printer Sections</strong></summary>

<br>

The canonical `eddy.cfg` template may contain commented reference examples for compatible printer sections.

When migrating, Install / Repair centralizes the active `bed_screws`, `screws_tilt_adjust`, `safe_z_home` or `homing_override`, and `z_tilt` or `quad_gantry_level` sections automatically. Inactive examples remain commented. If two incompatible methods are active, review the conflict before running the installer again.

</details>

---

## 5. Advanced / Technical Reference

<details>
<summary><strong>Installer Discovery</strong></summary>

<br>

<details>
<summary>↳ <strong>Active Configuration Tree</strong></summary>

<br>

The installer begins with `printer.cfg` and recursively follows active Klipper `[include ...]` directives.

Active files are always inspected, even if their filenames resemble backup files.

This determines what Klipper is actually using.

</details>

<details>
<summary>↳ <strong>Recursive Configuration Scan</strong></summary>

<br>

The installer also scans the configuration directory for inactive `.cfg` files that may contain Eddy-related configuration.

This broader scan is used for migration and cleanup detection.

</details>

<details>
<summary>↳ <strong>Historical Backup Filtering</strong></summary>

<br>

Inactive historical configuration backups are excluded before expensive Eddy-content analysis.

Examples include:

```text
printer-YYYYMMDD_HHMMSS.cfg
*.bak
*.backup
*.old
*.orig
```

Backup and archive directories are also filtered when appropriate.

Active configuration files are never skipped solely because they look like backups.

</details>

</details>

<details>
<summary><strong>Configuration Migration</strong></summary>

<br>

The installer reads the active includes starting at `printer.cfg`. It treats commented sections and Klipper's saved calibration block separately. Active Eddy-NG configurations, ambiguous probes, duplicate migration targets, missing exact include targets, and conflicting destination files need manual review before migration. Empty wildcard matches are allowed.

- A new `eddy/eddy.cfg` follows the bundled template. Existing options take precedence, including custom settings and multiline coordinate lists. Missing optional recommendations stay commented. Custom homing G-code is copied intact.
- Existing canonical files retain their layout. Install / Repair can supply missing settings and add external sections. Normal updates refuse edits to the user's configuration.
- Dedicated Eddy hardware, matching temperature compensation and active mesh, homing and leveling sections are centralized together. Primary and shared toolboard MCUs, unrelated sections, steppers and the saved calibration block stay in place. Unrecognized MCU names stay in their original files.
- Migrated lines remain between `Migrated by Eddy Tap Wizard` comments. An exact include is commented only if its target has no active content left or it is a replaced Wizard support include. Mixed files and wildcard includes remain active.
- Install / Repair moves `[save_variables]` from the Eddy probe file to `printer.cfg` and preserves its filename. A section already in `printer.cfg` or a shared include stays there. If missing, the installer adds it to `printer.cfg`. Identical paths are consolidated. Different paths require an interactive choice. Unattended setup stops for review. The installer leaves the data files untouched.
- The bundled Wizard files supply the active definitions for their macros. The final plan flags any differing definitions. On approval, the installer backs up and comments out matching originals or disables an obsolete Wizard include. Unrelated macros remain in place. An earlier installation that kept a custom definition needs Install / Repair. Unattended setup stops before replacing customized macros.
- The bundled `_SET_Z_FROM_PROBE` defaults to `METHOD=automatic`. Check any calls that relied on an old tap-only macro. Use `_SET_Z_FROM_PROBE METHOD=tap` where you specifically require tap.
- Headings and commented examples after a section stay in the original file. Inline comments and notes between migrated settings move with those settings.

**Recovery.** Before applying the plan the installer creates a timestamped folder under `eddy_wizard_backups/`. The migration's `manifest.json` maps every changed path to its original backup or indicates a newly created file with `null`. For manual recovery, review any later edits, restore the listed originals together, and remove only newly created files that you have verified still belong to that installation. Full uninstall is a separate operation. It restores portable settings to `printer.cfg` and does not reactivate the commented Eddy hardware.

To run the offline tests on Linux using disposable configurations:

```bash
python3 -B tests/test_installer.py -v
```

</details>

<details>
<summary><strong>File Ownership & Updates</strong></summary>

<br>

The Wizard distinguishes between installer-managed files and user-owned configuration.

User-owned:

```text
eddy/eddy.cfg
```

Wizard-managed support files:

```text
eddy/eddy_macros.cfg
eddy/eddy_setup_wizard.cfg
eddy/eddy_clear_calibration.cfg
```

The installer deploys all three support files as read-only copies (Linux mode `0444`). The worker macros live in `eddy_macros.cfg`. The setup and reset files contain their own prompts and helpers. Keep printer settings in the editable `eddy.cfg` and unrelated custom macros in your own file.

Read-only mode guards against accidental edits. The owner or a program with write access to the directory can still change permissions or replace files. The installer checks each managed file against its last installed checksum before updating and stops for review if the contents have been customized. Normal updates preserve user configuration.

</details>

<details>
<summary><strong>Python Modifications</strong></summary>

<br>

<details>
<summary>↳ <strong>gcode_shell_command.py</strong></summary>

<br>

The project may install `gcode_shell_command.py` when required by the Wizard.

Compatible existing copies are preserved when possible.

Installer ownership tracking is used so unrelated user files are not removed during uninstall.

</details>

</details>

<details>
<summary><strong>Backup & Recovery Behavior</strong></summary>

<br>

Installer backups are stored under:

```text
~/printer_data/config/eddy_wizard_backups/
```

Each installer run uses a timestamped backup directory.

Backups are created before configuration files are modified.

This allows manual restoration if a migration or configuration change needs to be rolled back.

</details>

---

## 6. Troubleshooting & Safety

<details>
<summary><strong>Installer Problems</strong></summary>

<br>

If installation stops unexpectedly:

1. Read the final `[FAIL]` or `[WARN]` message.
2. Run detect-only mode:

```bash
./install.sh --detect-only
```

3. Review the reported active native Eddy probes, Eddy-NG probes, and inactive Eddy candidates.
4. Check the latest timestamped backup directory before manually editing configuration.
5. If the failure is installer-specific and your native Eddy configuration is already functional, use the **Manual Installation / Installer Fallback** section above.

</details>

<details>
<summary><strong>Calibration Problems</strong></summary>

<br>

If a calibration stage fails:

- Confirm the printer is homed when required
- Confirm the probe can move safely through the requested Z range
- Confirm the correct Eddy probe is active
- Confirm the printer is mechanically stable
- Re-run only the failed Wizard stage when appropriate

</details>

<details>
<summary><strong>Eddy Tap Problems</strong></summary>

<br>

Tap calibration is sensitive to mechanical and electrical noise.

Potential sources of interference include:

- Fans
- Vibration
- Loose toolhead hardware
- Probe mounting movement
- Electrical noise
- Incorrect Tap calibration values

If Tap behavior is inconsistent, eliminate obvious vibration or airflow sources before recalibrating.

</details>

<details>
<summary><strong>Temperature Compensation Problems</strong></summary>

<br>

Thermal compensation requires compatible temperature sensing.

If the Eddy hardware does not provide usable temperature data, thermal calibration should not be expected to function correctly.

Verify the active `[temperature_probe ...]` and temperature sensor configuration before attempting thermal calibration.

</details>

<details>
<summary><strong>Backup / Recovery</strong></summary>

<br>

Before manual recovery, inspect:

```text
~/printer_data/config/eddy_wizard_backups/
```

The installer creates backups before modifying user configuration.

Restore only the files required to return the printer to the previous known-good state.

</details>

---

## 7. Project Information

<details>
<summary><strong>Compatibility</strong></summary>

<br>

This project targets current mainline Klipper native Eddy support.

The Wizard is intended for native Klipper `[probe_eddy_current ...]` configurations rather than alternate Eddy implementations.

</details>

<details>
<summary><strong>Credits</strong></summary>

<br>

Klipper Eddy Tap Wizard builds on native Klipper Eddy current probe support and the work of the Klipper community.

Additional credits and references can be listed here.

</details>

<details>
<summary><strong>Contributing</strong></summary>

<br>

Issues, testing feedback, documentation improvements, and pull requests are welcome.

When reporting installer problems, include:

- Installer output
- Relevant Eddy configuration
- Klipper version
- Connection type
- Whether the installation is fresh, migrated, or existing native Eddy
- Whether the automatic installer or manual fallback was used

</details>

<details>
<summary><strong>License</strong></summary>

<br>

Add the project's license information here.

</details>
