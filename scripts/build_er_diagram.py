"""Render a readable ER overview from the documented SQL table relationships."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "assets"
W, H = 1900, 1770
INK, EDGE, FILL = "#182536", "#536B85", "#E7EFF8"


def font(size):
    return ImageFont.truetype("C:/Windows/Fonts/arial.ttf", size)


def render():
    OUT.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (W, H), "white")
    draw = ImageDraw.Draw(image)
    title, header, body = font(34), font(27), font(23)
    draw.text((45, 22), "Warehouse entity relationships", fill=INK, font=title)
    draw.text((45, 67), "PK = primary key    1:N = one to many    N:M = many to many via relation table", fill=EDGE, font=body)

    def panel(y, name):
        draw.line((45, y, 1855, y), fill="#D9E0E8", width=2)
        draw.text((45, y + 12), name, fill=INK, font=header)

    def box(x, y, w, name, fields):
        h = 65 + len(fields) * 31
        draw.rounded_rectangle((x, y, x+w, y+h), radius=10, fill=FILL, outline=EDGE, width=2)
        draw.text((x+14, y+12), name, fill=INK, font=header)
        for n, field in enumerate(fields):
            draw.text((x+14, y+58+n*31), field, fill=INK, font=body)
        return (x, y, x+w, y+h)

    def line(points, label, label_at):
        draw.line(points, fill=EDGE, width=3)
        x, y = label_at
        bounds = draw.textbbox((x, y), label, font=body)
        draw.rectangle((bounds[0]-6,bounds[1]-3,bounds[2]+6,bounds[3]+3), fill="white")
        draw.text((x,y), label, fill=EDGE, font=body)

    panel(120, "Raw reviews and exact duplicate mapping")
    box(60,190,390,"source_file",["file_id PK", "sha256", "record_count / status"])
    box(640,190,450,"review",["source_review_id PK", "product_id / reviewer_id", "file_id / record_number"])
    box(1320,190,360,"reviewer",["reviewer_id PK"])
    box(60,440,390,"quarantine",["source_review_id PK", "raw_bytes / reasons_json"])
    box(640,440,450,"logical_review",["logical_review_id PK", "canonical_source_review_id"])
    box(1320,440,430,"product",["product_id PK (ASIN)", "crawl_status / classification"])
    line([(450,265),(640,265)],"1:N",(510,232))
    line([(1090,240),(1320,240)],"N:1",(1170,207))
    line([(250,348),(250,440)],"1:N",(267,375))
    line([(865,348),(865,440)],"N:1",(882,375))
    line([(1090,305),(1210,305),(1210,495),(1320,495)],"N:1",(1225,370))
    draw.text((640,600), "review_mapping preserves each raw-to-logical ID", fill=EDGE,font=body)

    panel(660, "Products, works and credited people")
    box(60,735,360,"product",["ASIN / edition facts"])
    box(650,735,450,"product_movie",["product_id / movie_id", "relation_type / match_status"])
    box(1370,735,410,"movie",["movie_id PK / imdb_id", "title / release_year"])
    box(650,980,450,"person",["person_id PK / external_id", "canonical_name"])
    box(1370,980,410,"movie_person",["movie_id / person_id", "role / billing_order"])
    line([(420,795),(650,795)],"1:N",(495,762))
    line([(1100,795),(1370,795)],"N:1",(1190,762))
    line([(1575,862),(1575,980)],"1:N",(1592,900))
    line([(1100,1040),(1370,1040)],"1:N",(1190,1007))
    draw.text((60,1000), "Product and movie: N:M", fill=EDGE,font=body)
    draw.text((60,1040), "Movie and person: N:M", fill=EDGE,font=body)
    draw.text((60,1080), "Collections retain product-level reviews.", fill=EDGE,font=body)

    panel(1170, "Field evidence and versioned choices")
    box(60,1250,420,"source_record",["source_record_id PK", "snapshot hash / locator"])
    box(650,1250,450,"field_assertion",["assertion_id PK", "entity_type / entity_id", "field_name / normalized_value"])
    box(1370,1250,450,"field_selection",["selection_id PK", "selected_assertion_id", "decision / is_current"])
    box(650,1510,450,"assertion_edge",["parent_assertion_id", "child_assertion_id"])
    line([(480,1315),(650,1315)],"1:N",(530,1282))
    line([(1100,1315),(1370,1315)],"1:N",(1200,1282))
    line([(875,1408),(875,1510)],"1:N",(892,1440))
    draw.text((60,1510), "Entity references are polymorphic.", fill=EDGE,font=body)
    draw.text((60,1550), "Version and run IDs retain history.", fill=EDGE,font=body)
    draw.text((1370,1510), "Current views filter active", fill=EDGE,font=body)
    draw.text((1370,1550), "evidence and field selections.", fill=EDGE,font=body)
    draw.text((45,1720), "Reference: sql/raw_schema.sql and sql/entity_schema.sql. Selected relationships are shown; see the schema for all constraints.", fill=EDGE,font=font(22))
    image.save(OUT / "warehouse_er.png", dpi=(180,180))


if __name__ == "__main__":
    render()
