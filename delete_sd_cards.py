"""
delete_sd_cards_safe.py

Safe Interactive SD Card Cleanup Script (Strict Pylint-compliant).

Features:
- Detects removable SD cards using psutil.
- For each detected card, checks if the drive is ready.
- Prompts the user per-card to confirm deletion (Y/N).
- Deletes only confirmed cards, showing progress with tqdm.
- Handles drive-not-ready and permission errors gracefully.
"""
import os
from pathlib import Path
from typing import List

import shutil
from tqdm import tqdm
import psutil


def find_sd_cards() -> List[Path]:
    """
    Return a list of pathlib.Path objects representing removable drives.

    Uses psutil.disk_partitions() and selects partitions whose options
    indicate they are removable.
    """
    sd_cards: List[Path] = []
    for part in psutil.disk_partitions(all=False):
        if "removable" in part.opts.lower():
            sd_cards.append(Path(part.mountpoint))
    return sd_cards


def is_drive_ready(sd_path: Path) -> bool:
    """
    Return True if the drive at sd_path is ready to be accessed.

    Attempts os.listdir on the path and catches OSError/PermissionError.
    """
    try:
        _ = os.listdir(sd_path)
        return True
    except (OSError, PermissionError):
        return False


def delete_sd_card(sd_path: Path) -> None:
    """
    Delete all files and folders on the SD card at sd_path.

    The function lists items at the root of sd_path and deletes files
    and directories. It reports progress with tqdm and handles common
    filesystem errors without raising them.
    """
    try:
        items = list(sd_path.iterdir())
    except (OSError, PermissionError) as err:
        print(f"⚠️ Cannot access {sd_path}: {err}")
        return

    if not items:
        print(f"⚠️ SD card {sd_path} is empty or not accessible.")
        return

    print(f"\n🗑️ Deleting contents of {sd_path}...")
    for item in tqdm(items, desc=f"Deleting {sd_path.name}", unit="item"):
        try:
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()
        except (OSError, PermissionError) as err:
            tqdm.write(f"❌ Failed to delete {item}: {err}")

    print(f"✅ Finished deleting SD card: {sd_path}")


def main() -> None:
    """
    Main interactive entry point for deleting SD card contents.

    - Detects removable SD cards.
    - For each card, checks readiness and prompts the user.
    - Deletes only when the user confirms 'Y'.
    """
    print("🔎 Detecting removable SD cards...")
    sd_cards = find_sd_cards()
    if not sd_cards:
        print("❌ No SD cards detected. Please insert and try again.")
        return

    print(f"\n💽 Detected {len(sd_cards)} SD card(s):")
    for index, sd in enumerate(sd_cards, start=1):
        print(f"   {index}. {sd}")

    for sd_card in sd_cards:
        if not is_drive_ready(sd_card):
            print(f"⚠️ SD card {sd_card} is not ready. Skipping.")
            continue

        while True:
            response = input(
                f"\n⚠️ Do you want to DELETE all data on {sd_card}? (Y/N): ").strip().upper()
            if response == "Y":
                delete_sd_card(sd_card)
                break
            if response == "N":
                print(f"⏭ Skipping SD card {sd_card}")
                break
            print("❌ Invalid input. Please type 'Y' for yes or 'N' for no.")

    print("\n🎉 Finished processing all SD cards!")


if __name__ == "__main__":
    main()
