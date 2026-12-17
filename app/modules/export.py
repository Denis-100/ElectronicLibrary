import csv
from io import StringIO
from fastapi.responses import Response
from datetime import datetime, timezone, timedelta


def export_filename(prefix: str) -> str:
    now = datetime.now(timezone(timedelta(hours=3)))
    timestamp = now.strftime("%Y-%m-%d_%H-%M-%S")

    return f"{prefix}_{timestamp}.csv"

def safe_cell(value):
    if isinstance(value, str):
        if value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value

    return value


def create_csv(filename: str, headers: list, rows: list) -> Response:
    output = StringIO()

    writer = csv.writer(output, delimiter=";")
    writer.writerow(headers)

    for row in rows:
        writer.writerow([safe_cell(value) for value in row])

    return Response(
        content=output.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition":
                f'attachment; filename="{filename}"'
        }
    )