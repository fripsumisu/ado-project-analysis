import csv
from collections.abc import Iterable
from pathlib import Path


OUTPUT_DIRECTORY = Path(__file__).resolve().parent.parent / "output"


def write_csv_rows(file_path: str | Path, headers: Iterable[str],
                   rows: Iterable[Iterable[object]]) -> None:
    Path(file_path).parent.mkdir(parents=True, exist_ok=True)
    with open(file_path, mode="w", newline="", encoding="utf-8") as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow(headers)
        writer.writerows(rows)
