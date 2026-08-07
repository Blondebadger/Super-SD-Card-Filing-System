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

Workflow:
  1. SCAN  — read-only pass across every connected SD card. Parses filenames,
     flags anomalies, and resolves exactly where every file WOULD be filed.
     Nothing is written to disk during this phase.
  2. SUMMARY — an aggregated, per-unit report is printed to the terminal
     (folder counts, date ranges, nights deployed/recorded, anomalies).
  3. CONFIRM — the user is asked Y/N whether to proceed.
  4. COMMIT — if confirmed, the exact plan built during the scan is executed:
     folders are created, files are copied (with retry + verification), and
     an anomaly log is written for anything flagged along the way.

Because the plan is fully resolved during the scan, the commit phase does not
re-run any matching/decision logic — it just materialises what was already
shown to the user, so the dry-run preview can never drift from reality.
"""

import shutil
import hashlib
import json
from pathlib import Path
from datetime import datetime, timedelta
from collections import defaultdict
from itertools import combinations
import time
from tqdm import tqdm
import psutil


# ── CONFIGURATION ─────────────────────────────────────────────────────────────

# Root folder where all organised files will be written.
DESTINATION_ROOT = Path("B:\\")

# Audio files are parsed and filed. Text files are copied alongside them
# unparsed. Anything else is flagged as an anomaly and left on the card.
AUDIO_EXTS = (".wav", ".mp3", ".flac")
TEXT_EXTS = (".txt",)

# Maximum number of days between recording sessions before they are treated
# as separate deployments rather than the same one.
DATE_GAP_DAYS = 10

# Recordings run overnight, so a "night" is defined as a 24h window starting
# at this hour — a 23:00 file and a 03:00 file both belong to the same night.
NIGHT_SHIFT_HOURS = 12

# Deployments longer than this many nights are flagged for review — real
# deployments run up to ~14 days, so this gives a safety margin above that.
MAX_EXPECTED_NIGHTS = 16

# Audio files smaller than this are flagged as possibly truncated/corrupt.
# Set with margin below the smallest known-good real recording (~1504 KB
# observed across ~30,000 files), so short-but-valid calls are never
# falsely flagged while genuinely truncated/partial copies still are.
MIN_FILE_SIZE_BYTES = 768000  # 750 KB

# A file whose date sits more than this many days from the median date of
# its own unit's recordings is flagged as a likely detector clock reset.
# Deliberately well above the max ~14-day deployment length so real
# recordings never trip it, regardless of when this script happens to run
# relative to when the card was actually collected.
CLOCK_RESET_OUTLIER_DAYS = 30

# Folders Windows/macOS silently create on removable drives (system
# housekeeping, not recording data) — never scanned or reported on.
SKIP_DIR_NAMES = {
    "System Volume Information", "$RECYCLE.BIN",
    ".Trashes", ".Spotlight-V100", ".fseventsd",
}
ANOMALY_LOG_PATH = Path("anomaly_log.jsonl")

# Set True to hash every copied file's full contents for verification
# (slower, fully rigorous). False checks file size only (fast, catches the
# large majority of real-world corruption/truncation).
FULL_HASH_VERIFICATION = False


# ── ANOMALY LOGGING ────────────────────────────────────────────────────────────

class Anomaly:
    """A single flagged issue, destined for the JSONL anomaly log."""

    def __init__(self, severity: str, category: str, detail: str,
                 card: str = "", unit: str = "", filename: str = ""):
        self.severity = severity      # "WARNING" or "INFO"
        self.category = category      # e.g. "unparseable_filename"
        self.detail = detail
        self.card = card
        self.unit = unit
        self.filename = filename

    def to_dict(self) -> dict:
        """Return this anomaly as a plain dict, ready for JSON serialisation."""
        d = {
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "severity": self.severity,
            "category": self.category,
            "detail": self.detail,
        }
        if self.card:
            d["card"] = self.card
        if self.unit:
            d["unit"] = self.unit
        if self.filename:
            d["filename"] = self.filename
        return d


def write_anomaly_log(anomalies: list[Anomaly], path: Path = ANOMALY_LOG_PATH) -> None:
    """Append every anomaly from this run to the JSONL anomaly log."""
    if not anomalies:
        return
    with open(path, "a", encoding="utf-8") as f:
        for anomaly in anomalies:
            f.write(json.dumps(anomaly.to_dict()) + "\n")


# ── DRIVE DETECTION ────────────────────────────────────────────────────────────

def find_sd_cards() -> list[Path]:
    """Return the mountpoints of every removable drive currently connected."""
    sd_cards = []
    for partition in psutil.disk_partitions(all=False):
        if "removable" in partition.opts.lower():
            sd_cards.append(Path(partition.mountpoint))
    return sd_cards


# ── FILENAME PARSING ───────────────────────────────────────────────────────────

def parse_sound_filename(filename: str) -> tuple[dict | None, str | None]:
    """
    Extract structured metadata from a sound file's filename.

    Expected filename format: '<JobNumber>U<UnitNumber>_<YYYYMMDD>_<HHMMSS>.<ext>'
    Example: '8416U2_20251020_000215.wav'

    Returns:
        (metadata, None) on success, where metadata has keys:
            'job'        — zero-padded 5-digit job number string
            'unit'       — e.g. 'U02'
            'date'       — datetime at midnight (for deployment-folder matching)
            'timestamp'  — full datetime including time (for night calculations)
        (None, error_message) on failure. This function has no side effects —
        callers are responsible for logging/printing as appropriate.
    """
    stem = Path(filename).stem

    try:
        u_index = stem.upper().index("U")
    except ValueError:
        return None, "No 'U' character found - cannot locate job/unit boundary"

    job = stem[:u_index].zfill(5)
    raw_unit = stem[u_index:u_index + 3].upper()
    unit_digits = raw_unit.removeprefix("U").rstrip("_")
    if not unit_digits.isdigit():
        return None, f"Could not extract a numeric unit number from '{raw_unit}'"
    unit = f"U{unit_digits.zfill(2)}"

    parts = stem.split("_")
    if len(parts) < 3:
        return None, f"Expected at least 3 underscore-separated parts, got {len(parts)}"

    try:
        timestamp = datetime.strptime(
            f"{parts[1]}_{parts[2]}", "%Y%m%d_%H%M%S")
    except ValueError as exc:
        return None, f"Could not parse date/time: {exc}"

    date = datetime(timestamp.year, timestamp.month, timestamp.day)
    return {"job": job, "unit": unit, "date": date, "timestamp": timestamp}, None


def find_timestamp_outliers(files_sorted: list[tuple[Path, dict]]) -> list[tuple[Path, dict]]:
    """
    Flag files whose date is a clear outlier relative to the rest of this
    unit's own recordings — the signature of a detector clock reset (flat
    battery, firmware fault). Deliberately relative to sibling files rather
    than to today's wall-clock date: recordings can sit for weeks between
    being made and this script running against them, so comparing to "now"
    would flag legitimate files depending purely on processing lag.
    """
    dates = sorted(meta["date"] for _, meta in files_sorted)
    median_date = dates[len(dates) // 2]
    return [
        (path, meta) for path, meta in files_sorted
        if abs((meta["date"] - median_date).days) > CLOCK_RESET_OUTLIER_DAYS
    ]


# ── NIGHT CALCULATIONS ─────────────────────────────────────────────────────────

def night_of(ts: datetime):
    """Map a timestamp onto the 'night' it belongs to. Recordings run roughly
    sunset-to-sunrise, so shifting back by NIGHT_SHIFT_HOURS before taking the
    date groups e.g. 23:00 and the following 03:00 into the same night."""
    return (ts - timedelta(hours=NIGHT_SHIFT_HOURS)).date()


def compute_night_stats(timestamps: list[datetime]) -> dict:
    """
    Given every recording timestamp for a unit, compute:
      - nights_deployed: span between first and last night (inclusive)
      - nights_recorded: count of nights that actually have recordings
      - missing_nights: list of dates within the span with no recordings
    A gap between nights_deployed and nights_recorded flags a likely
    detector fault (battery, card write failure) partway through deployment.
    """
    nights = sorted(set(night_of(ts) for ts in timestamps))
    first_night, last_night = nights[0], nights[-1]
    nights_deployed = (last_night - first_night).days + 1
    nights_recorded = len(nights)
    full_span = {first_night + timedelta(days=i)
                 for i in range(nights_deployed)}
    missing_nights = sorted(full_span - set(nights))
    return {
        "first_night": first_night,
        "last_night": last_night,
        "nights_deployed": nights_deployed,
        "nights_recorded": nights_recorded,
        "missing_nights": missing_nights,
    }


# ── DEPLOYMENT FOLDER NAMING ────────────────────────────────────────────────────

def get_folder_name(index: int, date: datetime) -> str:
    """Format: '<NN>-<MonthName> <DD.MM.YY>', e.g. '03-October 20.10.25'."""
    return f"{index:02d}-{date.strftime('%B')} {date.strftime('%d.%m.%y')}"


def parse_folder_date(folder_name: str) -> datetime | None:
    """Extract the date encoded in a deployment folder's name, or None if the
    folder doesn't match the expected naming pattern."""
    date_token = folder_name.split(" ")[-1]
    try:
        return datetime.strptime(date_token, "%d.%m.%y")
    except ValueError:
        return None


def preview_deployment_folder(statics_folder: Path, first_date: datetime,
                              planned_registry: dict[Path, list[str]]) -> tuple[str, bool]:
    """
    Read-only lookup: resolve which deployment folder a given date WOULD land
    in, considering both folders that already exist on disk and folders
    already planned earlier in this same scan (tracked in planned_registry,
    so two cards in one run that belong to the same new deployment correctly
    resolve to the same folder before either actually exists on disk).

    Returns (folder_name, already_exists) where already_exists is True if the
    folder is already present on disk (as opposed to newly planned this run).
    """
    existing_on_disk = (
        [f.name for f in statics_folder.iterdir() if f.is_dir()]
        if statics_folder.exists() else []
    )
    planned_this_run = planned_registry.setdefault(statics_folder, [])

    for name in existing_on_disk + planned_this_run:
        folder_date = parse_folder_date(name)
        if folder_date and abs((first_date - folder_date).days) <= DATE_GAP_DAYS:
            return name, (name in existing_on_disk)

    next_index = len(existing_on_disk) + len(planned_this_run) + 1
    new_name = get_folder_name(next_index, first_date)
    planned_this_run.append(new_name)
    return new_name, False


def reconcile_new_deployment_folder_names(unit_plans: list[dict]) -> None:
    """
    A newly-planned deployment folder's name is set by whichever unit group
    is resolved first, using only that group's own earliest date. If a later
    card contributes an even earlier date to the SAME new folder, the folder
    name must be corrected to reflect the true earliest date across all
    contributing groups — mirroring the original script's rename-on-discovery
    behaviour, but resolved before anything is shown or written, so the
    printed summary is already final.
    """
    groups: dict[tuple[Path, str], list[dict]] = defaultdict(list)
    for plan in unit_plans:
        if not plan["folder_exists"]:
            groups[(plan["statics_folder"],
                    plan["deployment_folder_name"])].append(plan)

    for (statics_folder, folder_name), plans in groups.items():
        true_earliest = min(p["date_range"][0] for p in plans)
        folder_index = int(folder_name.split("-")[0])
        correct_name = get_folder_name(folder_index, true_earliest)
        if correct_name == folder_name:
            continue
        for p in plans:
            p["deployment_folder_name"] = correct_name
            unit_num = p["unit"].removeprefix("U")
            p["unit_folder"] = statics_folder / \
                correct_name / f"{p['unit']} - Unit {unit_num}"


def resolve_job_folder(destination_root: Path, year: int, job: str) -> tuple[Path, Path, bool]:
    """Find an existing job folder (glob, to allow descriptive suffixes) or
    resolve where a new one would go. Returns (year_folder, job_folder, exists)."""
    year_folder = destination_root / str(year)
    candidates = list(year_folder.glob(
        f"{job}*")) if year_folder.exists() else []
    if candidates:
        return year_folder, candidates[0], True
    return year_folder, year_folder / job, False


# ── COPY + VERIFICATION ────────────────────────────────────────────────────────

def file_checksum(path: Path, chunk_size: int = 65536) -> str:
    """Return the SHA-256 hex digest of a file's full contents, read in chunks
    so large audio files don't need to be loaded into memory all at once."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_copy(src: Path, dest: Path, full_hash: bool = False) -> bool:
    """Cheap check by default (size match); full SHA-256 comparison if requested."""
    if not dest.exists():
        return False
    if src.stat().st_size != dest.stat().st_size:
        return False
    if full_hash:
        return file_checksum(src) == file_checksum(dest)
    return True


def safe_copy_and_verify(src: Path, dest: Path, retries: int = 5,
                         full_hash: bool = False) -> tuple[bool, str]:
    """Copy src → dest, verifying and retrying on failure. Returns (success, error_message)."""
    last_error = ""
    for attempt in range(1, retries + 1):
        try:
            shutil.copy2(src, dest)
        except (OSError, PermissionError) as exc:
            last_error = str(exc)
            tqdm.write(
                f"    ⚠️  Attempt {attempt}/{retries} failed for '{src.name}': {exc}")
            time.sleep(5)
            continue

        if verify_copy(src, dest, full_hash=full_hash):
            return True, ""

        last_error = "copy did not verify against source (size mismatch)"
        tqdm.write(
            f"    ⚠️  Verification failed for '{src.name}' "
            f"(attempt {attempt}/{retries}) - retrying"
        )
        time.sleep(2)

    return False, last_error


# ── SCAN PHASE (read-only) ──────────────────────────────────────────────────────

def is_in_skipped_dir(path: Path, root: Path) -> bool:
    """True if any parent folder of this file is a known OS-generated
    system folder (e.g. 'System Volume Information') that should be
    ignored entirely rather than scanned or reported as an anomaly."""
    try:
        rel_parts = path.relative_to(root).parts
    except ValueError:
        rel_parts = path.parts
    return any(part in SKIP_DIR_NAMES for part in rel_parts[:-1])


def scan_sd_card(sd_path: Path) -> tuple[dict, list[Anomaly]]:
    """
    Read-only scan of one SD card. Classifies every file, parses audio
    filenames, and flags per-file anomalies. Does not touch the destination.
    """
    anomalies: list[Anomaly] = []
    report = {"sound_files": [], "txt_files": [],
              "other_ext_counts": {}, "empty": False}

    all_files = [
        f for f in sd_path.rglob("*")
        if f.is_file() and not is_in_skipped_dir(f, sd_path)
    ]
    if not all_files:
        report["empty"] = True
        anomalies.append(Anomaly(
            "WARNING", "empty_card", "No files found on card", card=str(sd_path),
        ))
        return report, anomalies

    for f in tqdm(all_files, desc=f"  Scanning {sd_path.name}", unit="file"):
        ext = f.suffix.lower()

        if ext in AUDIO_EXTS:
            meta, error = parse_sound_filename(f.name)
            if meta is None:
                anomalies.append(Anomaly(
                    "WARNING", "unparseable_filename", error,
                    card=str(sd_path), filename=f.name,
                ))
                continue

            size = f.stat().st_size
            if size < MIN_FILE_SIZE_BYTES:
                anomalies.append(Anomaly(
                    "WARNING", "undersized_file",
                    f"File is only {size} bytes - possibly truncated or corrupt",
                    card=str(sd_path), unit=meta["unit"], filename=f.name,
                ))

            report["sound_files"].append((f, meta))

        elif ext in TEXT_EXTS:
            report["txt_files"].append(f)

        else:
            report["other_ext_counts"][ext] = report["other_ext_counts"].get(
                ext, 0) + 1

    for ext, count in report["other_ext_counts"].items():
        anomalies.append(Anomaly(
            "INFO", "unexpected_file_type",
            f"{count} file(s) with extension '{ext}' found - not copied",
            card=str(sd_path),
        ))

    return report, anomalies


def group_by_unit(sound_files: list[tuple[Path, dict]]) -> dict[tuple[str, str], list]:
    """Group parsed sound files by (job, unit), so each unit's files can be
    planned and filed independently even if several units share one card."""
    groups: dict[tuple[str, str], list] = defaultdict(list)
    for path, meta in sound_files:
        groups[(meta["job"], meta["unit"])].append((path, meta))
    return groups


def build_unit_plan(card_label: str, job: str, unit: str, files: list,
                    destination_root: Path, planned_registry: dict) -> dict:
    """Resolve, read-only, exactly where this unit's files would be filed."""
    files_sorted = sorted(files, key=lambda item: item[1]["timestamp"])
    first_date = files_sorted[0][1]["date"]
    last_date = files_sorted[-1][1]["date"]
    year = first_date.year

    _year_folder, job_folder, job_exists = resolve_job_folder(
        destination_root, year, job
    )
    nbw_folder = job_folder / "NBW"
    statics_folder = nbw_folder / "Statics"

    folder_name, folder_exists = preview_deployment_folder(
        statics_folder, first_date, planned_registry
    )
    unit_num = unit.removeprefix("U")
    unit_folder = statics_folder / folder_name / f"{unit} - Unit {unit_num}"

    night_stats = compute_night_stats(
        [meta["timestamp"] for _, meta in files_sorted])

    return {
        "card": card_label,
        "job": job,
        "unit": unit,
        "job_folder": job_folder,
        "job_exists": job_exists,
        "statics_folder": statics_folder,
        "deployment_folder_name": folder_name,
        "folder_exists": folder_exists,
        "unit_folder": unit_folder,
        "date_range": (first_date, last_date),
        "file_count": len(files_sorted),
        "_files_sorted": files_sorted,  # used to resolve the copy list after reconciliation
        **night_stats,
    }


def resolve_copy_list(plan: dict) -> None:
    """Second pass, run after folder-name reconciliation: checks which files
    already exist at the (now final) destination."""
    to_copy, already_filed = [], 0
    for path, _meta in plan["_files_sorted"]:
        dest = plan["unit_folder"] / path.name
        if dest.exists():
            already_filed += 1
        else:
            to_copy.append((path, dest))
    plan["to_copy"] = to_copy
    plan["already_filed"] = already_filed


def detect_cross_card_conflicts(unit_plans: list[dict]) -> list[Anomaly]:
    """Flag when two different cards resolve to the same job+unit with
    overlapping date ranges — almost always a card-labelling mistake."""
    anomalies = []
    by_key: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for plan in unit_plans:
        by_key[(plan["job"], plan["unit"])].append(plan)

    for (job, unit), plans in by_key.items():
        for a, b in combinations(plans, 2):
            if a["card"] == b["card"]:
                continue
            a_start, a_end = a["date_range"]
            b_start, b_end = b["date_range"]
            if a_start <= b_end and b_start <= a_end:
                anomalies.append(Anomaly(
                    "WARNING", "cross_card_conflict",
                    f"Cards '{a['card']}' and '{b['card']}' both resolve to "
                    f"job {job} unit {unit} with overlapping dates - check card labelling",
                    unit=unit,
                ))
    return anomalies


def scan_all_cards(
    sd_cards: list[Path], destination_root: Path
) -> tuple[list[dict], list[dict], list[Anomaly]]:
    """
    Full read-only scan across every connected card.
    Returns (card_summaries, unit_plans, anomalies).
    """
    anomalies: list[Anomaly] = []
    unit_plans: list[dict] = []
    card_summaries: list[dict] = []
    planned_registry: dict[Path, list[str]] = {}

    for sd_path in sd_cards:
        report, card_anomalies = scan_sd_card(sd_path)
        anomalies.extend(card_anomalies)

        if report["empty"]:
            card_summaries.append({
                "card": str(sd_path), "empty": True, "unit_plans": [], "txt_files": 0,
            })
            continue

        groups = group_by_unit(report["sound_files"])
        if len(groups) > 1:
            anomalies.append(Anomaly(
                "INFO", "multiple_units_on_card",
                f"{len(groups)} different units found on a single card - check card labelling",
                card=str(sd_path),
            ))

        card_unit_plans = []
        # txt summary files are assumed to belong to the card's dominant unit
        dominant_unit = max(groups.items(), key=lambda item: len(item[1]))[
            0] if groups else None

        for (job, unit), files in groups.items():
            plan = build_unit_plan(
                str(sd_path), job, unit, files, destination_root, planned_registry
            )
            plan["txt_files"] = list(report["txt_files"]) if (
                job, unit) == dominant_unit else []
            card_unit_plans.append(plan)
            unit_plans.append(plan)

        card_summaries.append({
            "card": str(sd_path), "empty": False,
            "txt_files": len(report["txt_files"]), "unit_plans": card_unit_plans,
        })

    reconcile_new_deployment_folder_names(unit_plans)
    for plan in unit_plans:
        resolve_copy_list(plan)

    # Flag once per distinct job, even if several units on different cards
    # share the same new job - avoids a duplicate note per unit.
    seen_new_jobs = set()
    for plan in unit_plans:
        if not plan["job_exists"] and plan["job"] not in seen_new_jobs:
            seen_new_jobs.add(plan["job"])
            anomalies.append(Anomaly(
                "INFO", "new_job_folder",
                f"No existing folder found for job {plan['job']} - a new job folder "
                f"will be created. Confirm this is a new job, not a mistyped job number.",
                unit=plan["unit"],
            ))

    for plan in unit_plans:
        for path, meta in find_timestamp_outliers(plan["_files_sorted"]):
            anomalies.append(Anomaly(
                "WARNING", "suspect_timestamp",
                f"Date {meta['date'].strftime('%d/%m/%Y')} is a clear outlier against "
                f"the rest of this unit's recordings - possible detector clock reset",
                card=plan["card"], unit=plan["unit"], filename=path.name,
            ))
        if plan["nights_deployed"] > MAX_EXPECTED_NIGHTS:
            anomalies.append(Anomaly(
                "WARNING", "excessive_deployment_length",
                f"{plan['nights_deployed']} nights exceeds the expected maximum of "
                f"{MAX_EXPECTED_NIGHTS} - check for a folder-matching or date issue",
                card=plan["card"], unit=plan["unit"],
            ))
        if plan["missing_nights"]:
            missing_str = ", ".join(d.strftime("%d/%m")
                                    for d in plan["missing_nights"])
            anomalies.append(Anomaly(
                "INFO", "missing_nights",
                f"{len(plan['missing_nights'])} night(s) with no recordings: {missing_str}",
                card=plan["card"], unit=plan["unit"],
            ))

    anomalies.extend(detect_cross_card_conflicts(unit_plans))

    return card_summaries, unit_plans, anomalies


# ── SUMMARY DISPLAY ─────────────────────────────────────────────────────────────

def print_summary(card_summaries: list[dict], anomalies: list[Anomaly]) -> None:
    """Print the aggregated dry-run report: per-unit file counts, date
    ranges, nights deployed/recorded, and a full anomaly breakdown."""
    print("\n" + "=" * 64)
    print("DRY RUN SUMMARY")
    print("=" * 64)

    total_files = total_to_copy = total_already_filed = 0

    for card in card_summaries:
        if card["empty"]:
            print(f"\nSD Card: {card['card']} — ⚠ empty (no files found)")
            continue

        card_file_count = sum(p["file_count"] for p in card["unit_plans"])
        print(
            f"\nSD Card: {card['card']} — {card_file_count} file(s) detected")

        for plan in card["unit_plans"]:
            dest_rel = f"{plan['statics_folder']}/{plan['deployment_folder_name']}/" \
                f"{plan['unit_folder'].name}"
            print(f"\n  → {dest_rel}")
            if not plan["job_exists"]:
                print(f"      🆕 New job folder — no existing folder found for job {plan['job']}. "
                      f"Confirm this isn't a mistyped job number.")

            copy_n, filed_n = len(plan["to_copy"]), plan["already_filed"]
            total_files += plan["file_count"]
            total_to_copy += copy_n
            total_already_filed += filed_n

            already_note = f" ({filed_n} already filed)" if filed_n else ""
            print(f"      {copy_n} file(s) → will be copied{already_note}")

            d0, d1 = plan["date_range"]
            print(
                f"      Date range: {d0.strftime('%d/%m/%Y')} to {d1.strftime('%d/%m/%Y')}")

            gap_note = ""
            if plan["nights_recorded"] < plan["nights_deployed"]:
                missing = plan["nights_deployed"] - plan["nights_recorded"]
                gap_note = f"   ⚠ {missing} night(s) missing"
            length_note = ""
            if plan["nights_deployed"] > MAX_EXPECTED_NIGHTS:
                length_note = "   ⚠ exceeds expected max deployment length"
            print(f"      Nights deployed: {plan['nights_deployed']}   "
                  f"Nights recorded: {plan['nights_recorded']}{gap_note}{length_note}")

        other_anomalies = [a for a in anomalies
                           if a.card == card["card"] and a.category == "unexpected_file_type"]
        for a in other_anomalies:
            print(f"\n  ⚠ {a.detail}")

    print("\n" + "-" * 64)
    print("TOTALS")
    print(f"  Cards scanned: {len(card_summaries)}")
    print(f"  Files detected: {total_files}")
    print(f"  Files to copy: {total_to_copy}")
    print(f"  Already filed (skipped): {total_already_filed}")

    warnings = [a for a in anomalies if a.severity == "WARNING"]
    infos = [a for a in anomalies if a.severity == "INFO"]
    print(
        f"  Anomalies: {len(anomalies)} ({len(warnings)} warning, {len(infos)} info)")

    if anomalies:
        print(f"\n  Anomaly detail (also written to {ANOMALY_LOG_PATH}):")
        for a in anomalies:
            scope = f"[{a.card or '-'}{' / ' + a.unit if a.unit else ''}]"
            name = f" {a.filename}" if a.filename else ""
            print(
                f"    {a.severity:7} {a.category:28} {scope}{name} — {a.detail}")

    print("=" * 64)


# ── COMMIT PHASE ────────────────────────────────────────────────────────────────

def commit_unit_plan(plan: dict) -> list[Anomaly]:
    """Materialise a previously-resolved plan: create folders, copy + verify files."""
    anomalies: list[Anomaly] = []

    deployment_folder = plan["statics_folder"] / plan["deployment_folder_name"]
    deployment_folder.mkdir(parents=True, exist_ok=True)
    plan["unit_folder"].mkdir(parents=True, exist_ok=True)

    txt_to_copy = [
        (f, plan["unit_folder"] / f.name) for f in plan.get("txt_files", [])
        if not (plan["unit_folder"] / f.name).exists()
    ]
    to_copy = plan["to_copy"] + txt_to_copy

    progress_label = f"  Copying {plan['unit']} from {plan['card']}"
    for src, dest in tqdm(to_copy, desc=progress_label, unit="file"):
        success, error = safe_copy_and_verify(
            src, dest, full_hash=FULL_HASH_VERIFICATION)
        if not success:
            anomalies.append(Anomaly(
                "WARNING", "copy_failed", error,
                card=plan["card"], unit=plan["unit"], filename=src.name,
            ))

    print(f"  ✅ Finished: {plan['unit']} from {plan['card']}")
    return anomalies


def commit_all(unit_plans: list[dict]) -> list[Anomaly]:
    """Commit every unit plan built during the scan phase, in order."""
    anomalies: list[Anomaly] = []
    for plan in unit_plans:
        anomalies.extend(commit_unit_plan(plan))
    return anomalies


# ── ENTRY POINT ─────────────────────────────────────────────────────────────────

def main() -> None:
    """Entry point: scan every connected card, show the dry-run summary,
    then copy for real only if the user confirms."""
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

    print("\n🔍 Scanning all cards (read-only preview - nothing will be written yet)...")
    card_summaries, unit_plans, anomalies = scan_all_cards(
        sd_cards, DESTINATION_ROOT)

    write_anomaly_log(anomalies)
    print_summary(card_summaries, anomalies)

    if not unit_plans:
        print("\n❌ No files were found that could be filed. Nothing to do.")
        return

    proceed = input("\nProceed with these actions? (Y/N): ").strip().lower()
    if proceed != "y":
        print("🚫 Cancelled - no files were copied. Review the anomaly log and re-run when ready.")
        return

    print("\n🚚 Committing - copying files for real...")
    commit_anomalies = commit_all(unit_plans)
    if commit_anomalies:
        write_anomaly_log(commit_anomalies)
        print(
            f"\n⚠️  {len(commit_anomalies)} file(s) failed to copy - see {ANOMALY_LOG_PATH}")

    print("\n🎉 All SD cards processed!")


if __name__ == "__main__":
    main()
