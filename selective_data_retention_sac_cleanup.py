"""
SD Card Sound File Cleanup Script (Script 2)
─────────────────────────────────────────────
Reads uploaded files from the destination server, identifies jobs that only
require 5 nights and 5 mornings of data, and removes excess .wav files.

Runs AFTER Script 1 has completed. SD cards are never touched.

Folder structure expected (built by Script 1):
    DESTINATION_ROOT/
    └── <Year>/
        └── <JobNumber - Site Name>/
            └── NBW/
                └── Statics/
                    └── <NN-Month DD.MM.YY>/
                        └── <UX - Unit X>/
                            └── <soundfiles...>

Safety features:
  - Operator selects specific job to process — no bulk runs
  - Year confirmation before any scanning begins
  - Dry run and summary displayed before any deletion
  - Operator must type CONFIRM to proceed — Enter cancels safely
  - Only .wav files are ever deleted
  - Script stops entirely if config file is missing or invalid
  - Default behaviour on any error is to KEEP files, never delete
  - Full deletion log written to B:\\config\\deletion_log.txt
  - Log appends — full history of all runs is always preserved
"""

from pathlib import Path
from datetime import datetime, timedelta
from tqdm import tqdm


# ── CONFIGURATION ─────────────────────────────────────────────────────────────

# Must match DESTINATION_ROOT in Script 1
DESTINATION_ROOT = Path("B:\\")

# Location of the job number reference list
CONFIG_PATH = DESTINATION_ROOT / "config" / "five_night_jobs.txt"

# Location of the deletion log
LOG_PATH = DESTINATION_ROOT / "config" / "deletion_log.txt"

# Number of nights to retain
NIGHTS_TO_KEEP = 5

# Cutoff hour — files before this hour belong to the previous night (morning)
# files from this hour onwards belong to the new night (evening)
# Noon is used as sunrise is always before 12:00 and sunset always after 12:00
# across all seasons in the UK, making this a reliable year-round split
MIDDAY_CUTOFF = 12


# ── STEP 2: LOAD AND VALIDATE JOB LIST ────────────────────────────────────────

def load_five_night_jobs(config_path: Path) -> set[str]:
    """
    Read the five_night_jobs.txt file and return a set of job numbers
    that require 5-night/5-morning trimming.

    - Lines beginning with # are treated as comments and ignored
    - Blank lines are ignored
    - Job numbers are stripped of whitespace and zero-padded to 5 digits
    - If the file cannot be found, is unreadable, or contains unexpected
      data the script stops entirely — no safe default, operator must verify

    Args:
        config_path: Path to the five_night_jobs.txt file

    Returns:
        Set of zero-padded 5-digit job number strings e.g. {'08413', '13579'}

    Raises:
        SystemExit: If the file is missing, unreadable, or contains invalid data
    """
    jobs = set()

    # Stop entirely if the config file is missing
    if not config_path.exists():
        print(f"\n❌ SCRIPT STOPPED — Job list not found at: {config_path}")
        print("   Please ensure five_night_jobs.txt exists in B:\\config\\")
        print("   No files have been deleted.")
        raise SystemExit(1)

    try:
        with open(config_path, "r", encoding="utf-8") as f:
            for line_number, line in enumerate(f, start=1):
                stripped = line.strip()

                # Skip comments and blank lines
                if not stripped or stripped.startswith("#"):
                    continue

                # Validate — job numbers must be numeric only
                if not stripped.isdigit():
                    print("\n❌ SCRIPT STOPPED — Unexpected data in five_night_jobs.txt")
                    print(f"   Line {line_number}: '{stripped}'")
                    print("   Job numbers must be numeric only.")
                    print("   Please check the file for accidental edits and retry.")
                    print("   No files have been deleted.")
                    raise SystemExit(1)

                # Zero pad to 5 digits to match server folder names
                padded = stripped.zfill(5)

                # Stop if the number exceeds 5 digits
                if len(padded) > 5:
                    print(
                        "\n❌ SCRIPT STOPPED — Invalid job number in five_night_jobs.txt")
                    print(
                        f"   Line {line_number}: '{stripped}' exceeds 5 digits.")
                    print("   Please check the file for accidental edits and retry.")
                    print("   No files have been deleted.")
                    raise SystemExit(1)

                jobs.add(padded)

    except (OSError, PermissionError) as exc:
        print(f"\n❌ SCRIPT STOPPED — Could not read job list: {exc}")
        print("   Please check file permissions on B:\\config\\five_night_jobs.txt")
        print("   No files have been deleted.")
        raise SystemExit(1) from exc

    print(f"✅ Loaded {len(jobs)} job(s) from five_night_jobs.txt")
    return jobs


# ── STEP 3: YEAR CONFIRMATION, JOB SELECTION, UNIT FOLDER SCAN ────────────────

def get_processing_year() -> int:
    """
    Determine the year folder to process.

    Defaults to the current year but asks the operator to confirm
    or correct it before proceeding. This prevents the script from
    accidentally acting on jobs from previous years.

    Returns:
        Integer year to process e.g. 2026

    Raises:
        SystemExit: If the operator enters an invalid year
    """
    current_year = datetime.now().year

    print(f"\n📅 Year to process: {current_year}")
    response = input(
        "   Press Enter to confirm or type the correct year: ").strip()

    if response == "":
        print(f"  ✅ Processing year: {current_year}")
        return current_year

    if response.isdigit() and len(response) == 4:
        confirmed_year = int(response)
        print(f"  ✅ Processing year: {confirmed_year}")
        return confirmed_year

    print(f"\n❌ SCRIPT STOPPED — Invalid year entered: '{response}'")
    print("   Please re-run the script and enter a 4 digit year e.g. 2026")
    print("   No files have been deleted.")
    raise SystemExit(1)


def select_job(destination_root: Path, five_night_jobs: set[str], year: int) -> Path:
    """
    Scan the year folder for jobs that appear in five_night_jobs and
    present the operator with a menu to select one job to process.

    Only jobs that are both:
      - Listed in five_night_jobs.txt, AND
      - Present as a folder on the drive
    will appear in the menu.

    Args:
        destination_root: Root of the destination hierarchy (B:\\)
        five_night_jobs:  Set of job numbers requiring trimming
        year:             The confirmed year to process

    Returns:
        Path to the selected job folder

    Raises:
        SystemExit: If year folder missing, no matching jobs found, or operator exits
    """
    # ── Confirm the year folder exists ─────────────────────────────────────
    year_folder = destination_root / str(year)

    if not year_folder.exists():
        print(f"\n❌ SCRIPT STOPPED — Year folder not found: {year_folder}")
        print(f"   Please check that {year} data exists on the drive.")
        print("   No files have been deleted.")
        raise SystemExit(1)

    print(f"\n🔍 Scanning: {year_folder}")

    # ── Find job folders that match the five night list ─────────────────────
    matched_jobs = []

    for job_folder in sorted(year_folder.iterdir()):
        if not job_folder.is_dir():
            continue

        # Extract job number from folder name e.g. '08413 - Ledbury' → '08413'
        job_number = job_folder.name[:5].strip()

        if job_number in five_night_jobs:
            matched_jobs.append(job_folder)

    # ── Stop if nothing found ───────────────────────────────────────────────
    if not matched_jobs:
        print(
            f"\n❌ SCRIPT STOPPED — No five-night jobs found on drive for {year}.")
        print("   Please check five_night_jobs.txt contains the correct job numbers")
        print("   and that the job data has been uploaded to the drive.")
        print("   No files have been deleted.")
        raise SystemExit(1)

    # ── Present the selection menu ──────────────────────────────────────────
    print(f"\n📋 Five-night jobs found for {year}:\n")
    for index, job_folder in enumerate(matched_jobs, start=1):
        print(f"   [{index}] {job_folder.name}")
    print()

    while True:
        response = input(
            "   Enter number to select job, or 0 to exit: ").strip()

        if response == "0":
            print("\n   Exiting. No files have been deleted.")
            raise SystemExit(0)

        if response.isdigit() and 1 <= int(response) <= len(matched_jobs):
            selected = matched_jobs[int(response) - 1]
            print(f"\n  ✅ Selected: {selected.name}")
            return selected

        print(
            f"   ⚠️  Invalid selection — please enter a number between 1 and {len(matched_jobs)}")


def find_unit_folders(job_folder: Path, destination_root: Path) -> list[Path]:  # pylint: disable=unused-argument
    """
    Navigate the folder structure within a selected job folder and return
    all unit folder paths found.

    Expected structure:
        <JobFolder>/
        └── NBW/
            └── Statics/
                └── <NN-Month DD.MM.YY>/
                    └── <UX - Unit X>/   ← this is what we return

    - Warns on unexpected folder structures without stopping
    - Stops cleanly if no unit folders are found

    Args:
        job_folder:       Path to the selected job folder
        destination_root: Root path used for clean relative path display

    Returns:
        List of Path objects pointing to each unit folder

    Raises:
        SystemExit: If NBW, Statics, or no unit folders are found
    """
    unit_folders = []

    # ── NBW folder ──────────────────────────────────────────────────────────
    nbw_folder = job_folder / "NBW"
    if not nbw_folder.exists():
        print(
            f"\n❌ SCRIPT STOPPED — NBW folder not found in '{job_folder.name}'")
        print("   No files have been deleted.")
        raise SystemExit(1)

    # ── Statics folder ──────────────────────────────────────────────────────
    statics_folder = nbw_folder / "Statics"
    if not statics_folder.exists():
        print(
            f"\n❌ SCRIPT STOPPED — Statics folder not found in '{job_folder.name}/NBW'")
        print("   No files have been deleted.")
        raise SystemExit(1)

    # ── Deployment folders ──────────────────────────────────────────────────
    deployment_folders = [f for f in statics_folder.iterdir() if f.is_dir()]

    if not deployment_folders:
        print(
            f"\n❌ SCRIPT STOPPED — No deployment folders found in '{job_folder.name}/NBW/Statics'")
        print("   No files have been deleted.")
        raise SystemExit(1)

    for deployment_folder in sorted(deployment_folders):

        # ── Unit folders ────────────────────────────────────────────────────
        unit_folder_list = [
            f for f in deployment_folder.iterdir() if f.is_dir()]

        if not unit_folder_list:
            print(
                f"  ⚠️  No unit folders found in '{deployment_folder.name}' — skipping")
            continue

        for unit_folder in sorted(unit_folder_list):
            print(
                f"  ✅ Found unit folder: {unit_folder.relative_to(destination_root)}")
            unit_folders.append(unit_folder)

    # ── Final check ─────────────────────────────────────────────────────────
    if not unit_folders:
        print(
            f"\n❌ SCRIPT STOPPED — No unit folders found in '{job_folder.name}'")
        print("   No files have been deleted.")
        raise SystemExit(1)

    print(f"\n📊 Total unit folders to process: {len(unit_folders)}")
    return unit_folders


# ── STEP 4: PARSE WAV FILES AND CALCULATE CUTOFF ──────────────────────────────

def parse_wav_datetime(filename: str) -> datetime | None:
    """
    Extract a datetime from a wav filename.

    Expected format: '<JJJJJUNN>_<YYYYMMDD>_<HHMMSS>.wav'
    Example: '08413U02_20260401_191500.wav'

    Only the date and time segments are used — the prefix is ignored
    entirely as job number consistency is handled at folder level.

    Args:
        filename: The raw filename string

    Returns:
        datetime object if successfully parsed, None if not
    """
    stem = Path(filename).stem

    try:
        parts = stem.split("_")

        if len(parts) != 3:
            print(f"  ⚠️  Unexpected filename format, skipping: '{filename}'")
            return None

        # Combine date and time segments and parse as a single datetime
        dt = datetime.strptime(f"{parts[1]}_{parts[2]}", "%Y%m%d_%H%M%S")
        return dt

    except ValueError:
        print(
            f"  ⚠️  Could not parse datetime from filename, skipping: '{filename}'")
        return None


def calculate_cutoff(first_datetime: datetime, nights_to_keep: int) -> datetime:
    """
    Calculate the cutoff datetime beyond which files should be deleted.

    Logic:
      - Day 0 is the date of the first recorded file
      - Each night spans from 12:00 on day N to 11:59 on day N+1
      - After nights_to_keep nights we cut off at 12:00 on day N+nights_to_keep

    Example:
      First file:  20260401_191500  → Day 0 = 1st April
      Nights kept: 5
      Cutoff:      20260406_120000  → 6th April at 12:00

      Keep:   anything before 06/04/2026 12:00:00
      Delete: anything from  06/04/2026 12:00:00 onwards

    Args:
        first_datetime: datetime of the earliest wav file in the unit folder
        nights_to_keep: number of nights to retain (from NIGHTS_TO_KEEP config)

    Returns:
        datetime representing the cutoff point
    """
    cutoff_date = first_datetime.date() + timedelta(days=nights_to_keep)
    cutoff = datetime(cutoff_date.year, cutoff_date.month, cutoff_date.day,
                      MIDDAY_CUTOFF, 0, 0)
    return cutoff


def analyse_unit_folder(unit_folder: Path) -> dict | None:
    """
    Scan a unit folder, parse all wav file datetimes, and calculate
    which files to keep and which to delete based on the cutoff.

    Builds the full summary needed for the QA display and confirmation step:
      - First recorded file
      - Last file to keep
      - First file to delete
      - Last file on unit
      - Cutoff datetime
      - Lists of files to keep and files to delete

    Only processes .wav files — all other file types are ignored entirely.

    Args:
        unit_folder: Path to the unit folder to analyse

    Returns:
        Dict containing summary data and file lists, or None if the folder
        contains no parseable wav files or nothing to delete
    """
    # ── Gather and parse all wav files ─────────────────────────────────────
    wav_files = sorted(unit_folder.glob("*.wav"))

    if not wav_files:
        print(f"  ⚠️  No wav files found in '{unit_folder.name}' — skipping")
        return None

    # Parse datetimes from filenames, skip any that cannot be parsed
    parsed_files: list[tuple[Path, datetime]] = []

    for wav in wav_files:
        dt = parse_wav_datetime(wav.name)
        if dt:
            parsed_files.append((wav, dt))

    if not parsed_files:
        print(
            f"  ⚠️  No parseable wav files in '{unit_folder.name}' — skipping")
        return None

    # Sort chronologically — earliest first
    parsed_files.sort(key=lambda item: item[1])

    # ── Calculate cutoff ────────────────────────────────────────────────────
    first_file, first_dt = parsed_files[0]
    cutoff = calculate_cutoff(first_dt, NIGHTS_TO_KEEP)

    # ── Split into keep and delete lists ────────────────────────────────────
    keep = [(f, dt) for f, dt in parsed_files if dt < cutoff]
    delete = [(f, dt) for f, dt in parsed_files if dt >= cutoff]

    # ── If nothing to delete, report recording duration and return None ─────
    if not delete:
        last_file, last_dt = parsed_files[-1]
        nights_present = (last_dt.date() - first_dt.date()).days

        print(f"  ℹ️  '{unit_folder.name}' — no excess files found.")
        print(
            f"      Unit recorded for approximately {nights_present} night(s)")
        print(
            f"      First file: {first_file.name}  ({first_dt.strftime('%d/%m/%Y %H:%M')})")
        print(
            f"      Last file:  {last_file.name}  ({last_dt.strftime('%d/%m/%Y %H:%M')})")

        if nights_present < NIGHTS_TO_KEEP:
            print(
                f"  ⚠️  WARNING — fewer than {NIGHTS_TO_KEEP} nights of data present.")
            print(
                f"      Expected {NIGHTS_TO_KEEP} nights, approximately {nights_present} found.")
            print("      This may indicate early battery failure or early collection.")

        return None

    # ── Build summary for QA display ────────────────────────────────────────
    last_keep_file, last_keep_dt = keep[-1] if keep else (None, None)
    first_del_file, first_del_dt = delete[0]
    last_del_file,  last_del_dt = delete[-1]

    return {
        "unit_folder":  unit_folder,
        "cutoff":       cutoff,
        "first_file":   (first_file,      first_dt),
        "last_keep":    (last_keep_file,  last_keep_dt),
        "first_delete": (first_del_file,  first_del_dt),
        "last_file":    (last_del_file,   last_del_dt),
        "keep":         keep,
        "delete":       delete,
        "total_files":  len(parsed_files),
    }


# ── STEP 5: QA SUMMARY DISPLAY AND CONFIRM PROMPT ─────────────────────────────

def display_unit_summary(analysis: dict, destination_root: Path) -> None:
    """
    Display a formatted QA summary for a single unit folder showing
    exactly which files will be kept and deleted before any action is taken.

    Args:
        analysis:         Output dict from analyse_unit_folder()
        destination_root: Root path used for clean relative path display
    """
    unit_folder = analysis["unit_folder"]
    cutoff = analysis["cutoff"]
    first_file,  first_dt = analysis["first_file"]
    last_keep,   last_keep_dt = analysis["last_keep"]
    first_del,   first_del_dt = analysis["first_delete"]
    last_del,    last_del_dt = analysis["last_file"]
    keep = analysis["keep"]
    delete = analysis["delete"]
    total = analysis["total_files"]

    # Extract job, deployment and unit from the folder path for clean display
    # Path structure: .../Year/Job/NBW/Statics/Deployment/Unit
    parts = unit_folder.parts
    job_name = parts[-4]
    deployment = parts[-2]
    unit_name = parts[-1]

    print("\n" + "━" * 54)
    print(f"  Job:         {job_name}")
    print(f"  Deployment:  {deployment}")
    print(f"  Unit:        {unit_name}")
    print()
    print(f"  First recorded file:   {first_file.name}")
    print(f"                         ({first_dt.strftime('%d/%m/%Y %H:%M')})")
    print()

    if last_keep and last_keep_dt:
        print(f"  Last file to keep:     {last_keep.name}")
        print(
            f"                         ({last_keep_dt.strftime('%d/%m/%Y %H:%M')})")
    else:
        print("  Last file to keep:     — (no files fall before cutoff)")

    print()
    print(f"  First file to delete:  {first_del.name}")
    print(
        f"                         ({first_del_dt.strftime('%d/%m/%Y %H:%M')})")
    print()
    print(f"  Last file on unit:     {last_del.name}")
    print(
        f"                         ({last_del_dt.strftime('%d/%m/%Y %H:%M')})")
    print()
    print(f"  Cutoff:      {cutoff.strftime('%d/%m/%Y %H:%M:%S')}  "
          f"(Day 0 + {NIGHTS_TO_KEEP} nights)")
    print()
    print(f"  Files to keep:    {len(keep)}")
    print(f"  Files to delete:  {len(delete)}")
    print(f"  Total files:      {total}")
    print("━" * 54)


def display_job_summary(analyses: list[dict], job_folder: Path) -> None:
    """
    Display a grand total summary across all units in the selected job
    after all individual unit summaries have been shown.

    Args:
        analyses:   List of analysis dicts from analyse_unit_folder()
        job_folder: Path to the selected job folder
    """
    total_keep = sum(len(a["keep"]) for a in analyses)
    total_delete = sum(len(a["delete"]) for a in analyses)
    total_files = sum(a["total_files"] for a in analyses)

    print("\n" + "━" * 54)
    print(f"  JOB SUMMARY: {job_folder.name}")
    print("━" * 54)
    print(f"  Units processed:  {len(analyses)}")
    print(f"  Total to keep:    {total_keep}")
    print(f"  Total to delete:  {total_delete}")
    print(f"  Total files:      {total_files}")
    print("━" * 54)


def write_dry_run_log(analyses: list[dict], job_folder: Path) -> None:
    """
    Write a dry run report to the deletion log file detailing exactly
    which files would be deleted and which would be retained.

    Appends to the log rather than overwriting so a full history of
    all runs is preserved.

    Args:
        analyses:   List of analysis dicts from analyse_unit_folder()
        job_folder: Path to the selected job folder
    """
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

        with open(LOG_PATH, "a", encoding="utf-8") as log:
            log.write("\n" + "=" * 54 + "\n")
            log.write("DRY RUN REPORT\n")
            log.write(f"Job:       {job_folder.name}\n")
            log.write(
                f"Timestamp: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}\n")
            log.write("=" * 54 + "\n")

            for analysis in analyses:
                unit_folder = analysis["unit_folder"]
                cutoff = analysis["cutoff"]
                keep = analysis["keep"]
                delete = analysis["delete"]

                log.write(f"\nUnit: {unit_folder.name}\n")
                log.write(f"Cutoff: {cutoff.strftime('%d/%m/%Y %H:%M:%S')}\n")
                log.write(f"Files to keep:   {len(keep)}\n")
                log.write(f"Files to delete: {len(delete)}\n")
                log.write("\n-- FILES TO DELETE --\n")
                for f, dt in analysis["delete"]:
                    log.write(
                        f"  {f.name}  ({dt.strftime('%d/%m/%Y %H:%M')})\n")
                log.write("\n-- FILES TO KEEP --\n")
                for f, dt in analysis["keep"]:
                    log.write(
                        f"  {f.name}  ({dt.strftime('%d/%m/%Y %H:%M')})\n")

            total_delete = sum(len(a["delete"]) for a in analyses)
            total_keep = sum(len(a["keep"]) for a in analyses)
            log.write("\n" + "=" * 54 + "\n")
            log.write(f"TOTAL TO DELETE: {total_delete}\n")
            log.write(f"TOTAL TO KEEP:   {total_keep}\n")
            log.write("=" * 54 + "\n")

        print(f"\n  📝 Dry run log written to: {LOG_PATH}")

    except (OSError, PermissionError) as exc:
        print(f"\n  ⚠️  Could not write log file: {exc}")
        print("      Summaries displayed above are still valid.")


def confirm_deletion(analyses: list[dict], job_folder: Path,
                     destination_root: Path) -> bool:
    """
    Display all unit summaries and the job summary, write the dry run log,
    then prompt the operator to confirm or cancel deletion.

    Always performs a dry run display first. The operator must type CONFIRM
    to proceed — pressing Enter cancels safely with no files deleted.

    Args:
        analyses:         List of analysis dicts from analyse_unit_folder()
        job_folder:       Path to the selected job folder
        destination_root: Root path for display purposes

    Returns:
        True if operator confirmed deletion, False if cancelled
    """
    # ── Display individual unit summaries ───────────────────────────────────
    for analysis in analyses:
        display_unit_summary(analysis, destination_root)

    # ── Display job level grand total ───────────────────────────────────────
    display_job_summary(analyses, job_folder)

    # ── Write dry run log ───────────────────────────────────────────────────
    write_dry_run_log(analyses, job_folder)

    # ── Prompt operator ─────────────────────────────────────────────────────
    print("\n🔍 DRY RUN — no files have been deleted.")
    print(f"   Full report written to: {LOG_PATH}")
    print()
    print("   Review the summary above and the log file.")
    print("   Type CONFIRM to proceed with deletion, or press Enter to exit: ",
          end="")

    response = input().strip()

    if response == "CONFIRM":
        print("\n  ✅ Confirmed — proceeding with deletion.")
        return True

    print("\n   Cancelled. No files have been deleted.")
    return False


# ── STEP 6: DELETION AND FINAL LOGGING ────────────────────────────────────────

def delete_files(analyses: list[dict], job_folder: Path) -> None:
    """
    Delete all files marked for deletion across all unit folders,
    logging every deletion to the permanent audit log.

    Only .wav files are ever deleted — this is enforced by the fact
    that analyses are built exclusively from .wav file scans.

    Deletion is wrapped in try/except at the individual file level —
    a failure on one file is logged and reported but does not stop
    the deletion of remaining files.

    After deletion, a final summary is written to the log and printed
    to the screen.

    Args:
        analyses:   List of analysis dicts from analyse_unit_folder()
        job_folder: Path to the selected job folder
    """
    total_deleted = 0
    total_failed = 0
    failed_files = []

    timestamp = datetime.now().strftime('%d/%m/%Y %H:%M:%S')

    # ── Open log in append mode — must succeed before any deletion begins ───
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        log_file = open(LOG_PATH, "a", encoding="utf-8")
    except (OSError, PermissionError) as exc:
        print(
            f"\n❌ SCRIPT STOPPED — Could not open log file for writing: {exc}")
        print("   No files have been deleted.")
        print("   Please check permissions on B:\\config\\")
        raise SystemExit(1) from exc

    try:
        # ── Write deletion session header to log ────────────────────────────
        log_file.write("\n" + "=" * 54 + "\n")
        log_file.write("DELETION RUN\n")
        log_file.write(f"Job:       {job_folder.name}\n")
        log_file.write(f"Timestamp: {timestamp}\n")
        log_file.write("=" * 54 + "\n")

        # ── Process each unit ───────────────────────────────────────────────
        for analysis in analyses:
            unit_folder = analysis["unit_folder"]
            to_delete = analysis["delete"]

            print(f"\n🗑️  Deleting from: {unit_folder.name}")
            log_file.write(f"\nUnit: {unit_folder.name}\n")
            log_file.write(f"Files to delete: {len(to_delete)}\n\n")

            for file_path, dt in tqdm(to_delete, desc="  Deleting", unit="file"):
                try:
                    file_path.unlink()
                    log_file.write(f"  DELETED: {file_path.name}"
                                   f"  ({dt.strftime('%d/%m/%Y %H:%M')})\n")
                    total_deleted += 1

                except (OSError, PermissionError) as exc:
                    tqdm.write(
                        f"  ⚠️  Failed to delete '{file_path.name}': {exc}")
                    log_file.write(f"  FAILED:  {file_path.name}"
                                   f"  ({dt.strftime('%d/%m/%Y %H:%M')})"
                                   f"  ERROR: {exc}\n")
                    failed_files.append(file_path)
                    total_failed += 1

        # ── Write final summary to log ──────────────────────────────────────
        log_file.write("\n" + "=" * 54 + "\n")
        log_file.write("DELETION COMPLETE\n")
        log_file.write(f"Successfully deleted: {total_deleted}\n")
        log_file.write(f"Failed:               {total_failed}\n")
        log_file.write("=" * 54 + "\n")

    finally:
        # Always close the log file even if something goes wrong mid deletion
        log_file.close()

    # ── Print final summary to screen ──────────────────────────────────────
    print("\n" + "━" * 54)
    print("  DELETION COMPLETE")
    print(f"  Job:                  {job_folder.name}")
    print(f"  Successfully deleted: {total_deleted}")

    if total_failed > 0:
        print(f"\n  ⚠️  Failed to delete:   {total_failed}")
        print("   The following files could not be deleted:")
        for f in failed_files:
            print(f"     • {f.name}")
        print(f"\n   These files have been logged in: {LOG_PATH}")
        print("   Please check permissions and delete manually.")
    else:
        print("  Failed:               0")

    print(f"\n  Full log written to: {LOG_PATH}")
    print("━" * 54)


# ── MAIN ──────────────────────────────────────────────────────────────────────

def main() -> None:
    """
    Entry point — orchestrates the full cleanup workflow.

    1. Validates destination root exists
    2. Loads and validates the five night job list
    3. Confirms the year to process
    4. Presents job selection menu
    5. Finds all unit folders within the selected job
    6. Analyses each unit folder to build keep/delete lists
    7. Displays QA summary and dry run report
    8. Prompts operator to CONFIRM or cancel
    9. Performs deletion and writes final audit log
    """
    print("\n🦇 SD Card Sound File Cleanup Script")
    print("━" * 54)

    # ── Validate destination root ───────────────────────────────────────────
    if not DESTINATION_ROOT.exists():
        print(
            f"\n❌ SCRIPT STOPPED — Destination root not found: {DESTINATION_ROOT}")
        print("   Please check the drive is connected and try again.")
        print("   No files have been deleted.")
        return

    print(f"🗂️  Destination: {DESTINATION_ROOT.resolve()}")

    # ── Step 2: Load job list ───────────────────────────────────────────────
    five_night_jobs = load_five_night_jobs(CONFIG_PATH)

    # ── Step 3: Year confirmation, job selection, unit folder scan ──────────
    year = get_processing_year()
    job_folder = select_job(DESTINATION_ROOT, five_night_jobs, year)
    unit_folders = find_unit_folders(job_folder, DESTINATION_ROOT)

    # ── Step 4: Analyse each unit folder ───────────────────────────────────
    print("\n🔬 Analysing unit folders...")
    analyses = []

    for unit_folder in unit_folders:
        result = analyse_unit_folder(unit_folder)
        if result:
            analyses.append(result)

    if not analyses:
        print("\n  ℹ️  No excess files found across any unit folders.")
        print("   Nothing to delete — exiting.")
        return

    # ── Steps 5 & 6: QA summary, confirm, and delete ───────────────────────
    confirmed = confirm_deletion(analyses, job_folder, DESTINATION_ROOT)

    if confirmed:
        delete_files(analyses, job_folder)
    print("\n✅ Script complete.")


if __name__ == "__main__":
    main()
