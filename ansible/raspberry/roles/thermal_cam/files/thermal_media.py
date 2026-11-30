import csv
from collections import Counter
from datetime import date
import io
import zipfile

MEDIA_EXPORTS = {
    "books": ("library.csv", {"Book Id", "Title", "Exclusive Shelf", "Date Read", "My Rating"}),
    "films": ("ratings.csv", {"Const", "Title", "Title Type", "Date Rated", "Your Rating", "Genres"}),
}
MEDIA_MAX_BYTES = 8 * 1024 * 1024


def summarize_media_export(kind, payload):
    filename, required = MEDIA_EXPORTS[kind]
    if payload.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            matches = [entry for entry in archive.infolist()
                       if not entry.is_dir() and entry.filename.rsplit("/", 1)[-1].lower() == filename]
            if len(matches) != 1 or matches[0].file_size > MEDIA_MAX_BYTES:
                raise ValueError(f"The archive must contain one {filename} file up to 8 MB.")
            payload = archive.read(matches[0])
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig")), strict=True)
    if not required.issubset(reader.fieldnames or ()):
        raise ValueError(f"Choose the {filename} export.")
    books = kind == "books"
    id_key = "Book Id" if books else "Const"
    rows = {}
    for row in reader:
        if None in row or any(row[field] is None for field in required) or not row[id_key].strip():
            raise ValueError("The CSV contains an incomplete row.")
        rows[row[id_key]] = row
    if not rows:
        raise ValueError("The export contains no records.")

    categories = Counter()
    selected = []
    for row in rows.values():
        category = row["Exclusive Shelf" if books else "Title Type"].strip()
        categories[category] += 1
        if category in (("read",) if books else ("Movie", "TV Movie")):
            selected.append(row)

    years = Counter()
    genres = Counter()
    recent = []
    ratings = []
    for row in selected:
        raw_date = row["Date Read" if books else "Date Rated"].strip().replace("/", "-")
        try:
            stamp = date.fromisoformat(raw_date)
        except ValueError:
            pass
        else:
            years[stamp.year] += 1
            recent.append((stamp.isoformat(), row["Title"][:180]))
        try:
            rating = float(row["My Rating" if books else "Your Rating"])
        except ValueError:
            pass
        else:
            if 0 < rating <= (5 if books else 10):
                ratings.append(rating)
        if not books:
            genres.update(dict.fromkeys(genre.strip() for genre in row["Genres"].split(",") if genre.strip()).keys())

    return {
        "count": len(selected), "total": len(rows),
        "average": round(sum(ratings) / len(ratings), 1) if ratings else None,
        "queue": categories["to-read"] if books else categories["TV Series"] + categories["TV Mini Series"],
        "years": dict(years), "dated": sum(years.values()),
        "genres": genres.most_common(5),
        "recent": sorted(recent, reverse=True)[:3],
    }
