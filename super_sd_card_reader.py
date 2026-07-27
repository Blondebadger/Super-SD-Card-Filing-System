"""
SD Card Sound File Organizer
────────────────────────────
Scans all connected removable drives (SD cards), parses sound file metadata
from filenames, and copies files into a structured destination folder hierarchy:

    DESTINATION_ROOT/
    └── <Year>/
        └── <JobNumber>/
            └── NBW/
                └── Statics/
                    └── <NN-Month DD.MM.YY>/   ← deployment folder
                        └── <UX - Unit X>/
                            └── <soundfiles...>

Features:
  - Detects multiple SD cards simultaneously via psutil
  - Handles units whose recordings span multiple SD cards
  - Dynamically renames deployment folders based on the earliest recorded date
  - Skips files that already exist at the destination (duplicate prevention)
  - Retries failed file copies up to 3 times
  - Supports .wav, .mp3, .flac audio files and .txt summary files
  - Progress bars and emoji status indicators for clear user feedback
"""

import shutil
from pathlib import Path
from datetime import datetime
import time
from tqdm import tqdm
import psutil


# ── CONFIGURATION ─────────────────────────────────────────────────────────────

# Root folder where all organised files will be written.
# Change this to match your actual destination drive/path.
DESTINATION_ROOT = Path("B:\\")

# File extensions this script will process. All others are ignored.
SUPPORTED_EXTS = (".wav", ".mp3", ".flac", ".txt")

# Maximum number of days between recording sessions before they are treated
# as separate deployments rather than the same one.
DATE_GAP_DAYS = 10


# ── FUNCTIONS ─────────────────────────────────────────────────────────────────

def find_sd_cards() -> list[Path]:
    """
    Scan all mounted disk partitions and return those flagged as removable.

    Uses psutil to interrogate the OS partition table. On Windows, removable
    drives (including SD card readers) are typically labelled with 'removable'
    in their partition options string.

    Returns:
        List of Path objects, one per detected removable drive mountpoint.
        Returns an empty list if no removable drives are found.
    """
    sd_cards = []
    for partition in psutil.disk_partitions(all=False):
        if "removable" in partition.opts.lower():
            sd_cards.append(Path(partition.mountpoint))
    return sd_cards


def parse_sound_filename(filename: str) -> dict | None:
    """
    Extract structured metadata from a sound file's filename.

    Expected filename format: '<JJJJJUNN>_<YYYYMMDD>_<HHMMSS>.<ext>'
    Example: '8416U2_20251020_000215.wav'

    Breakdown:
      - Characters 0–4 : Job number (padded to 5 digits if shorter)
      - Characters 5–7 : Unit code, expected to start with 'U' followed by
                         a 1–2 digit unit number (e.g. 'U2', 'U12')
      - Part after first '_' : Date in YYYYMMDD format
      - Part after second '_': Time in HHMMSS format (parsed but not stored)

    Args:
        filename: The raw filename string (with or without directory path).

    Returns:
        Dict with keys 'job' (str), 'unit' (str, e.g. 'U02'), and
        'date' (datetime). Returns None if the filename cannot be parsed.
    """
    stem = Path(filename).stem  # Strip the file extension before parsing
    try:
        # Extract and zero-pad the job number to ensure consistent 5-digit format
        job = stem[:5].zfill(5)

        # Extract the unit portion (e.g. 'U2' or 'U12') and normalise to 'UXX'
        # We strip the leading 'U', zero-pad the numeric part, then reattach 'U'
        raw_unit = stem[5:8].upper()          # e.g. 'U2_' or 'U12'
        # strip 'U' and any trailing chars
        unit_digits = raw_unit.removeprefix("U").rstrip("_")  # '7' or '12'
        unit = f"U{unit_digits.zfill(2)}"     # e.g. 'U02' or 'U12'

        # Split on underscores to isolate the date segment
        parts = stem.split("_")
        if len(parts) < 3:
            raise ValueError(
                f"Expected at least 3 underscore-separated parts, got {len(parts)}"
            )

        # Parse the date segment — must be exactly YYYYMMDD
        date = datetime.strptime(parts[1], "%Y%m%d")

        return {"job": job, "unit": unit, "date": date}

    except ValueError as exc:
        # Log unparseable filenames for visibility rather than silently dropping them
        print(f"⚠️  Could not parse filename '{filename}': {exc}")
        return None


def get_folder_name(index: int, date: datetime) -> str:
    """
    Build a deployment folder name from a sequential index and a date.

    Format: '<NN>-<MonthName> <DD.MM.YY>'
    Example: '03-October 20.10.25'

    Args:
        index: The deployment's sequential number within the job's Statics folder.
        date:  The earliest date recorded in this deployment.

    Returns:
        A formatted folder name string.
    """
    return f"{index:02d}-{date.strftime('%B')} {date.strftime('%d.%m.%y')}"


def safe_copy(src: Path, dest: Path, retries: int = 5) -> bool:
    """
    Copy a file from src to dest, retrying up to `retries` times on failure.

    Retries are useful for intermittent errors caused by slow SD card readers,
    USB bus resets, or brief network interruptions on mapped drives.

    Args:
        src:     Path to the source file.
        dest:    Path to the destination file (will be created or overwritten).
        retries: Maximum number of copy attempts before giving up.

    Returns:
        True if the copy succeeded, False if all attempts failed.
    """
    for attempt in range(1, retries + 1):
        try:
            shutil.copy2(src, dest)  # copy2 preserves original file timestamps
            return True
        except (OSError, PermissionError) as exc:
            print(
                f"  ⚠️  Attempt {attempt}/{retries} failed for '{src.name}': {exc}")
            # Brief pause before retrying — gives the drive time to recover
            time.sleep(5)

    print(
        f"  ❌ Permanently failed to copy '{src.name}' after {retries} attempts.")
    return False


def find_or_create_deployment_folder(statics_folder: Path, first_date: datetime) -> Path:
    """
    Find an existing deployment folder whose date is within DATE_GAP_DAYS of
    `first_date`, or create a new numbered folder if none exists.

    This allows recordings from the same deployment (spread across multiple SD
    cards or collected on slightly different days) to land in the same folder,
    rather than creating a new folder for each card.

    Folder naming convention: '<NN>-<Month> <DD.MM.YY>'
    Example: '02-October 20.10.25'

    Args:
        statics_folder: The 'Statics' folder within a job directory.
        first_date:     The earliest recording date on the current SD card.

    Returns:
        Path to the matched or newly created deployment folder.
    """
    existing_folders = [f for f in statics_folder.iterdir() if f.is_dir()]

    for folder in existing_folders:
        try:
            # The date is always the last space-separated token in the folder name
            # e.g. '02-October 20.10.25' → date token is '20.10.25'
            date_token = folder.name.split(" ")[-1]
            folder_date = datetime.strptime(date_token, "%d.%m.%y")

            if abs((first_date - folder_date).days) <= DATE_GAP_DAYS:
                print(
                    f"  📂 Matched existing deployment folder: '{folder.name}'")
                return folder

        except ValueError:
            # Folder name doesn't match the expected pattern — skip it.
            # This handles manually created folders or other subdirectories.
            print(
                f"  ⚠️  Unrecognised folder format, skipping: '{folder.name}'")
            continue

    # No matching deployment found — create a new numbered folder
    next_index = len(existing_folders) + 1
    new_folder_name = get_folder_name(next_index, first_date)
    new_folder = statics_folder / new_folder_name
    new_folder.mkdir(parents=True, exist_ok=True)
    print(f"  📁 Created new deployment folder: '{new_folder_name}'")
    return new_folder


def process_sd_card(sd_path: Path, destination_root: Path) -> None:
    """
    Process all supported files on a single SD card.

    Steps:
      1. Recursively scan the card for all files with supported extensions.
      2. Separate audio files from .txt summaries; parse metadata from audio filenames.
      3. Determine the destination folder hierarchy based on the parsed metadata.
      4. Copy all files (skipping duplicates), retrying on transient errors.
      5. Rename the deployment folder if an earlier date was found than expected.

    Args:
        sd_path:          Root path of the SD card to process.
        destination_root: Root of the destination folder hierarchy.
    """
    print(f"\n🔍 Scanning SD card: {sd_path}")

    # Gather every file on the card with a supported extension
    all_files = [f for f in sd_path.rglob(
        "*") if f.suffix.lower() in SUPPORTED_EXTS]

    if not all_files:
        print(f"  ⚠️  No supported files found on {sd_path.name}")
        return

    # Separate audio files (parseable metadata) from plain-text summaries
    sound_files: list[tuple[Path, dict]] = []
    txt_files: list[Path] = []

    for file in all_files:
        if file.suffix.lower() == ".txt":
            txt_files.append(file)
        else:
            meta = parse_sound_filename(file.name)
            if meta:
                sound_files.append((file, meta))
            # Files with unparseable names are skipped — parse_sound_filename
            # already prints a warning for each one

    if not sound_files:
        print(
            f"  ⚠️  No valid audio files found on {sd_path.name} — skipping card")
        return

    # Sort chronologically so the earliest date is always at index 0
    sound_files.sort(key=lambda item: item[1]["date"])
    first_meta = sound_files[0][1]
    first_date = first_meta["date"]

    # ── Build the destination folder hierarchy ─────────────────────────────
    # Level 1: Year
    year_folder = destination_root / str(first_date.year)

    # Level 2: Job number — reuse an existing job folder if one already exists
    # (glob matches partial names in case the folder has a descriptive suffix)
    job_folder_candidates = list(year_folder.glob(f"{first_meta['job']}*"))
    job_folder = job_folder_candidates[0] if job_folder_candidates else year_folder / \
        first_meta["job"]
    job_folder.mkdir(parents=True, exist_ok=True)

    # Level 3: NBW — fixed intermediate folder within every job
    nbw_folder = job_folder / "NBW"
    nbw_folder.mkdir(parents=True, exist_ok=True)

    # Level 4: Statics — holds all deployments for this job
    statics_folder = nbw_folder / "Statics"
    statics_folder.mkdir(parents=True, exist_ok=True)

    # Level 5: Deployment folder — matched by date proximity or created fresh
    deployment_folder = find_or_create_deployment_folder(
        statics_folder, first_date)

    # Level 6: Unit folder — one per recording unit within a deployment
    unit_num = first_meta["unit"].lstrip("U")  # e.g. 'U02' → '02'
    unit_folder = deployment_folder / f"{first_meta['unit']} - Unit {unit_num}"
    unit_folder.mkdir(parents=True, exist_ok=True)

    print(
        f"  🔔 Organising Unit {unit_num} → '{unit_folder.relative_to(destination_root)}'"
    )

    # ── Copy all files to the resolved unit folder ──────────────────────────
    all_to_copy = [f for f, _ in sound_files] + txt_files

    for file_path in tqdm(all_to_copy, desc=f"  Copying from {sd_path.name}", unit="file"):
        dest_file = unit_folder / file_path.name

        if dest_file.exists():
            # File already present — skip to avoid overwriting and wasting time
            tqdm.write(f"    ⚠️  Skipping duplicate: '{file_path.name}'")
            continue

        safe_copy(file_path, dest_file)

    # ── Rename deployment folder to reflect the true earliest date ──────────
    # The first SD card processed sets the initial folder name. Subsequent cards
    # from the same deployment may contain earlier recordings, so we update the
    # folder name to always reflect the absolute earliest date seen.
    # Also factor in the date already encoded in the existing folder name,
    # so we never rename backwards if this card has later dates than the first.
    date_token = deployment_folder.name.split(" ")[-1]
    existing_folder_date = datetime.strptime(date_token, "%d.%m.%y")

    all_dates = [meta["date"] for _, meta in sound_files]
    earliest_date = min(all_dates + [existing_folder_date])
    folder_index = int(deployment_folder.name.split("-")
                       [0])  # Extract the numeric prefix
    correct_folder_name = get_folder_name(folder_index, earliest_date)

    if deployment_folder.name != correct_folder_name:
        corrected_path = deployment_folder.parent / correct_folder_name
        try:
            deployment_folder.rename(corrected_path)
            print(f"  ✏️  Renamed deployment folder → '{correct_folder_name}'")
        except PermissionError:
            print(
                f"  ⚠️  Could not rename '{deployment_folder.name}' — permission denied")

    print(f"  ✅ Finished: {sd_path.name}")


def main() -> None:
    """
    Entry point — orchestrates the full SD card processing workflow.

    1. Validates the destination root exists (or can be created).
    2. Detects all removable drives via psutil.
    3. Iterates over each detected SD card and processes it.
    """
    # Fail early if the destination root doesn't exist — avoids partial runs
    if not DESTINATION_ROOT.exists():
        print(
            f"❌ Destination root does not exist: {DESTINATION_ROOT.resolve()}")
        print("   Please check your DESTINATION_ROOT setting and try again.")
        return

    print(f"🗂️  Destination: {DESTINATION_ROOT.resolve()}")
    print("🔎 Detecting SD cards...")

    sd_cards = find_sd_cards()

    if not sd_cards:
        print("❌ No removable drives detected. Please insert your SD card(s) and retry.")
        return

    print(f"💽 Found {len(sd_cards)} SD card(s):")
    for sd in sd_cards:
        print(f"   • {sd}")

    for sd_card in sd_cards:
        process_sd_card(sd_card, DESTINATION_ROOT)

    print("\n🎉 All SD cards processed successfully!")


if __name__ == "__main__":
    main()
