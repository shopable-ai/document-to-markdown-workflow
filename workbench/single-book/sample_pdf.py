#!/usr/bin/env python3
"""Generate a reproducible five-page PDF for local conversion testing.

The fixture and its original prose may be copied, modified, and redistributed
for any purpose. It contains no third-party text, images, or embedded fonts.
"""

import argparse
from pathlib import Path
from textwrap import wrap


CHAPTERS = (
    (
        "A Notebook for the Rain Garden",
        "The little rain garden beside the library began as a shallow hollow. "
        "When the roof drains spilled during a storm, the hollow caught the water "
        "long enough for it to sink into the soil. By the next morning the path "
        "was dry and the stones still held a dark band marking the water level.",
        "Mara brought a notebook to record what she saw. She wrote down the time, "
        "the shape of the clouds, and the places where the soil stayed wet. Her "
        "notes gave the library volunteers a simple record to compare after the "
        "next storm. Each entry described one visit in plain language.",
    ),
    (
        "Choosing a Place to Watch",
        "The volunteers met at the library steps and followed the edge of the "
        "path around the garden. From the steps they could see the inlet from "
        "the roof and the shallow opening where surplus water left the garden. "
        "They chose a flat stone as the starting point for every observation.",
        "Mara made a small sketch with the library at the top of the page and "
        "the path along the left edge. She left room around each feature for "
        "later notes. A clear view of the ground mattered more to the group "
        "than a drawing with every flower and leaf in it.",
    ),
    (
        "Making a Short Visit Count",
        "On wet mornings the volunteers took their notes from the path. They "
        "looked for the point where clear water met the gravel and checked "
        "whether a little current was still moving near the inlet. They marked "
        "the view from the flat stone before walking to the far end.",
        "Ivo noticed that two people could use the word deep for quite different "
        "views. He suggested describing the water against the stone instead. "
        "The next entry said the water had reached halfway up the pale band. "
        "The group could compare that note with every later visit.",
    ),
    (
        "Reading the Dry Days",
        "A dry afternoon gave the volunteers time to look closely at the soil. "
        "Small leaves had collected in the low spots and fine gravel had moved "
        "a little farther down the inlet. The shape of the rest of the garden "
        "was easy to see once the surface water was gone.",
        "Mara added a short note about the leaves and traced the new edge of the "
        "gravel on her sketch. She left a blank line for questions about an "
        "uncertain mark near the path. At the next meeting the group could look "
        "at that spot together before deciding what had left the mark.",
    ),
    (
        "Leaving Notes for the Next Group",
        "At the end of the month the notebook went back to the library desk. "
        "The volunteers placed the map near the front and wrote a short account "
        "of the first storm beside it. The notes from later visits stayed in "
        "date order so another reader could follow the changes in the garden.",
        "The final entry invited the next group to begin at the flat stone and "
        "add one page of their own. It gave them a place to stand and a few "
        "questions to consider on a wet morning. From there they could make "
        "their own observations and leave the record a little richer.",
    ),
)


def page_stream(title: str, paragraphs: list[str]) -> bytes:
    commands = ["BT", "/F1 22 Tf", "1 0 0 1 72 700 Tm", f"({title}) Tj"]
    y = 655
    commands.append("/F1 12 Tf")
    for paragraph in paragraphs:
        for line in wrap(paragraph, width=72):
            commands.extend((f"1 0 0 1 72 {y} Tm", f"({line}) Tj"))
            y -= 18
        y -= 12
    commands.append("ET")
    return ("\n".join(commands) + "\n").encode("ascii")


def sample_pdf() -> bytes:
    page_refs = " ".join(f"{number} 0 R" for number in range(4, 4 + len(CHAPTERS) * 2, 2))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {len(CHAPTERS)} /Kids [{page_refs}] >>".encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for title, *paragraphs in CHAPTERS:
        stream = page_stream(title, paragraphs)
        contents_id = len(objects) + 2
        page = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            "/Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {contents_id} 0 R >>"
        )
        objects.append(page.encode("ascii"))
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream")

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [b"0000000000 65535 f \n"]
    for number, body in enumerate(objects, start=1):
        offsets.append(f"{len(pdf):010d} 00000 n \n".encode("ascii"))
        pdf.extend(f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n")

    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    pdf.extend(b"".join(offsets))
    pdf.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
    return bytes(pdf)


def main() -> None:
    parser = argparse.ArgumentParser(description="Write an original five-page PDF conversion sample.")
    parser.add_argument("output", type=Path, help="path to the PDF to create")
    args = parser.parse_args()
    with args.output.open("xb") as output:
        output.write(sample_pdf())


if __name__ == "__main__":
    main()
