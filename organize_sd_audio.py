"""
SD Card Sound File Organizer - Final Pylint-Clean Version
- Detects multiple SD cards
- Handles units spanning multiple SD cards
- Dynamic deployment folder renaming based on earliest date
- Skips duplicate files
- Supports TXT summaries along with sound files
- Emojis and progress bars for user feedback
"""

import shutil
from pathlib import Path
from datetime import datetime
import time
from tqdm import tqdm
import psutil

# === CONFIGURATION ===
# Change to your destination root
DESTINATION_ROOT = Path("B:\\")
SUPPORTED_EXTS = (".wav", ".mp3", ".flac", ".txt")  # Include TXT summary files
DATE_GAP_DAYS = 2  # Max gap between deployments in days

# === FUNCTIONS ===


def find_sd_cards():
    """Detect all removable drives (SD cards) and return list of Paths."""
    sd_cards = []
    for part in psutil.disk_partitions(all=False):
        if "removable" in part.opts.lower():
            sd_cards.append(Path(part.mountpoint))
    return sd_cards


def parse_sound_filename(filename: str):
    """
    Extract metadata from sound filename e.g. '8416U2_20251020_000215.wav'.
    Normalizes job number to 5 digits and unit number to 2 digits.
    """
    base = Path(filename).stem
    try:
        job = base[:5].zfill(5)
        unit_code = base[5:8].upper().replace("U", "U").zfill(3)[1:]
        parts = base.split("_")
        if len(parts) < 3:
            raise ValueError("Filename missing expected underscores")
        date_str = parts[1]
        date = datetime.strptime(date_str, "%Y%m%d")
        return {"job": job, "unit": f"U{unit_code}", "date": date}
    except ValueError:
        return None


def get_folder_name(index: int, date: datetime) -> str:
    """Return folder name like '01-October 20.10.25'."""
    formatted_date = date.strftime("%d.%m.%y")
    month_name = date.strftime("%B")
    return f"{index:02d}-{month_name} {formatted_date}"


def safe_copy(src: Path, dest: Path, retries: int = 3):
    """Copy a file safely, retrying in case of network errors."""
    for attempt in range(1, retries + 1):
        try:
            shutil.copy2(src, dest)
            return True
        except (OSError, PermissionError) as e:
            print(f"⚠️ Attempt {attempt} failed copying {src.name}: {e}")
            time.sleep(1)
    print(f"❌ Failed to copy {src.name} after {retries} attempts.")
    return False


def find_or_create_deployment_folder(statics_folder: Path, first_date: datetime):
    """
    Determines if a deployment folder already exists for the date range or creates
    a new one. Returns the Path to the folder.
    """
    existing_folders = [f for f in statics_folder.iterdir() if f.is_dir()]

    for folder in existing_folders:
        try:
            folder_date_str = folder.name.split("-")[-1].strip().split(" ")[-1]
            folder_date = datetime.strptime(folder_date_str, "%d.%m.%y")
            if abs((first_date - folder_date).days) <= DATE_GAP_DAYS:
                return folder
        except (ValueError, IndexError):
            continue

    # No matching folder, create new
    next_index = len(existing_folders) + 1
    new_folder = statics_folder / get_folder_name(next_index, first_date)
    new_folder.mkdir(parents=True, exist_ok=True)
    return new_folder


def process_sd_card(sd_path: Path, destination_root: Path):
    """Process all files on a single SD card."""
    print(f"\n🔍 Scanning SD card: {sd_path}")

    all_files = [f for f in sd_path.rglob(
        "*") if f.suffix.lower() in SUPPORTED_EXTS]
    if not all_files:
        print(f"⚠️ No supported files found on {sd_path}")
        return

    sound_files, txt_files = [], []
    for f in all_files:
        if f.suffix.lower() == ".txt":
            txt_files.append(f)
        else:
            meta = parse_sound_filename(f.name)
            if meta:
                sound_files.append((f, meta))

    if not sound_files:
        print(f"⚠️ No valid sound files found on {sd_path}")
        return

    sound_files.sort(key=lambda x: x[1]["date"])
    first_meta = sound_files[0][1]
    first_date = first_meta["date"]

    year_folder = destination_root / str(first_date.year)
    job_folder_candidates = list(year_folder.glob(f"{first_meta['job']}*"))
    job_folder = job_folder_candidates[0] if job_folder_candidates else year_folder / \
        first_meta['job']
    job_folder.mkdir(parents=True, exist_ok=True)

    statics_folder = job_folder / "Statics"
    statics_folder.mkdir(parents=True, exist_ok=True)

    deployment_folder = find_or_create_deployment_folder(
        statics_folder, first_date)

    unit_num = first_meta["unit"].replace("U", "")
    unit_folder = deployment_folder / f"{first_meta['unit']} - Unit {unit_num}"
    unit_folder.mkdir(parents=True, exist_ok=True)

    print(
        f"🔔 Reminder: Organizing Unit {unit_num} from SD card '{sd_path.name}' "
        f"into folder '{unit_folder}'"
    )

    all_to_copy = [f for f, _ in sound_files] + txt_files
    for file_path in tqdm(all_to_copy, desc=f"Copying files from {sd_path.name}", unit="file"):
        dest_file = unit_folder / file_path.name
        if dest_file.exists():
            tqdm.write(f"⚠️ Skipping {file_path.name}, already exists.")
            continue
        safe_copy(file_path, dest_file)

    all_dates = [f[1]["date"] for f in sound_files]
    earliest_date = min(all_dates)
    folder_index = int(deployment_folder.name.split("-")[0])
    new_folder_name = get_folder_name(folder_index, earliest_date)
    if deployment_folder.name != new_folder_name:
        new_path = deployment_folder.parent / new_folder_name
        try:
            deployment_folder.rename(new_path)
            print(f"✏️ Renamed deployment folder to '{new_folder_name}'")
        except PermissionError:
            print(f"⚠️ Cannot rename {deployment_folder}, permission denied.")

    print(f"✅ Finished SD card: {sd_path.name}")


def main():
    """Main workflow."""
    print(f"🔎 Destination root: {DESTINATION_ROOT.resolve()}")
    print("🔎 Detecting SD cards...")
    sd_cards = find_sd_cards()
    if not sd_cards:
        print("❌ No SD cards detected. Please insert and try again.")
        return

    print(f"💽 Detected {len(sd_cards)} SD card(s):")
    for sd in sd_cards:
        print(f"   • {sd}")

    for sd_card in sd_cards:
        process_sd_card(sd_card, DESTINATION_ROOT)

    print("\n🎉 All SD cards processed successfully!")
    print(f"Destination root: {DESTINATION_ROOT.resolve()}")


if __name__ == "__main__":
    main()
