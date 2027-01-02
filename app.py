import io
import json
import os
import re
from datetime import datetime
from flask import Flask, render_template, request, jsonify, send_file, make_response

from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.graphics.shapes import Drawing, Circle, String

app = Flask(__name__)

MAX_PRODUCTS_LIMIT = 200
PRODUCTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "products.json")


def load_saved_products():
    """Load products from products.json if present; return None if not saved yet."""
    if os.path.exists(PRODUCTS_FILE):
        try:
            with open(PRODUCTS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list) and len(data) > 0:
                    return data[:MAX_PRODUCTS_LIMIT]
        except Exception:
            pass
    return None


def save_products_to_file(products_list):
    """Persist updated products list (up to 200 items) to products.json."""
    trimmed_list = products_list[:MAX_PRODUCTS_LIMIT]
    with open(PRODUCTS_FILE, "w", encoding="utf-8") as f:
        json.dump(trimmed_list, f, ensure_ascii=False, indent=2)
    return len(trimmed_list)


def create_omksm_logo(size=64) -> Drawing:
    """Create the circular OM KSM Fruits & Vegetables vector logo for the PDF."""
    d = Drawing(size, size)
    scale = size / 120.0

    def cx(x):
        return x * scale

    def cy(y):
        return (120 - y) * scale

    d.add(
        Circle(
            cx(60),
            cy(60),
            56 * scale,
            fillColor=colors.white,
            strokeColor=colors.HexColor("#e5e7eb"),
            strokeWidth=1 * scale,
        )
    )

    dots = [
        (60, 10, 6, "#f39c12"), (76, 13, 5.5, "#84c225"), (91, 21, 6, "#e74c3c"),
        (102, 34, 5.5, "#f1c40f"), (109, 49, 6, "#689f38"), (110, 65, 5.5, "#e67e22"),
        (104, 81, 6, "#27ae60"), (93, 94, 5.5, "#c0392b"), (78, 104, 6, "#f39c12"),
        (60, 109, 6.5, "#84c225"), (42, 104, 6, "#e74c3c"), (27, 94, 5.5, "#8e44ad"),
        (16, 81, 6, "#2ecc71"), (10, 65, 5.5, "#f1c40f"), (11, 49, 6, "#e67e22"),
        (18, 34, 5.5, "#c0392b"), (29, 21, 6, "#689f38"), (44, 13, 5.5, "#f39c12"),
        (68, 10, 2.5, "#0d5c36"), (84, 16, 2.5, "#0d5c36"), (98, 27, 2.5, "#0d5c36"),
        (107, 42, 2.5, "#0d5c36"), (107, 73, 2.5, "#0d5c36"), (86, 100, 2.5, "#0d5c36"),
        (34, 100, 2.5, "#0d5c36"), (13, 73, 2.5, "#0d5c36"), (13, 42, 2.5, "#0d5c36"),
        (36, 16, 2.5, "#0d5c36"),
    ]
    for x, y, r, hex_col in dots:
        d.add(Circle(cx(x), cy(y), r * scale, fillColor=colors.HexColor(hex_col), strokeColor=None))

    d.add(
        String(
            cx(60),
            cy(47),
            "OM KSM",
            textAnchor="middle",
            fontName="Helvetica-Bold",
            fontSize=13 * scale,
            fillColor=colors.HexColor("#b91c1c"),
        )
    )
    d.add(
        String(
            cx(60),
            cy(64),
            "FRUITS &",
            textAnchor="middle",
            fontName="Helvetica-Bold",
            fontSize=11.5 * scale,
            fillColor=colors.HexColor("#e67e22"),
        )
    )
    d.add(
        String(
            cx(60),
            cy(79),
            "VEGETABLES",
            textAnchor="middle",
            fontName="Helvetica-Bold",
            fontSize=11 * scale,
            fillColor=colors.HexColor("#4d7c0f"),
        )
    )

    return d


def extract_invoice_no(order: dict) -> str:
    """Extract Invoice No from order['invoiceNo'] or fallback to [OMKSM-XXXX] inside items."""
    inv = str(order.get("invoiceNo") or "").strip()
    if inv:
        return inv

    items_str = str(order.get("items") or "").strip()
    match = re.match(r"^\[(.*?)\]", items_str)
    if match and match.group(1).strip():
        return match.group(1).strip()

    return "OMKSM-0001"


def parse_item_lines(items_multiline: str, fallback_items: str = ""):
    """
    Parse item lines like:
    'Tomato - Hybrid (Loose) — 2 kg = ₹90'
    ONLY splitting on em-dash (—) or en-dash (–), NOT on hyphen (-) inside product names.
    """
    raw = (items_multiline or "").strip()
    if not raw and fallback_items:
        cleaned = re.sub(r"^\[.*?\]\s*", "", fallback_items)
        raw = "\n".join([part.strip() for part in cleaned.split(",") if part.strip()])

    rows = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue

        match = re.match(
            r"^(.*?)\s*[—–]\s*([^=]+?)\s*=\s*(?:₹|Rs\.?)?\s*(\d+(?:\.\d+)?)\s*$",
            line,
            re.IGNORECASE,
        )
        if match:
            name = match.group(1).strip()
            qty = match.group(2).strip()
            amount = float(match.group(3))
            rows.append((name, qty, f"Rs. {int(amount) if amount.is_integer() else round(amount, 2)}"))
        else:
            rows.append((line, "-", "-"))
    return rows


def build_invoice_pdf(order: dict) -> io.BytesIO:
    """Generate a clean A4 PDF invoice in memory with logo & refund policy."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=36,
        leftMargin=36,
        topMargin=32,
        bottomMargin=32,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "OmksmTitle",
        parent=styles["Heading1"],
        fontSize=19,
        textColor=colors.HexColor("#0d5c36"),
        spaceAfter=3,
    )
    subtitle_style = ParagraphStyle(
        "OmksmSub",
        parent=styles["Normal"],
        fontSize=9.5,
        textColor=colors.HexColor("#4b5563"),
        leading=13,
    )
    section_style = ParagraphStyle(
        "SectionHead",
        parent=styles["Heading3"],
        fontSize=11,
        textColor=colors.HexColor("#0d5c36"),
        spaceBefore=10,
        spaceAfter=6,
    )
    policy_title_style = ParagraphStyle(
        "PolicyTitle",
        parent=styles["Normal"],
        fontSize=9.5,
        textColor=colors.HexColor("#0d5c36"),
        fontName="Helvetica-Bold",
        spaceAfter=3,
    )
    policy_body_style = ParagraphStyle(
        "PolicyBody",
        parent=styles["Normal"],
        fontSize=8.5,
        textColor=colors.HexColor("#374151"),
        leading=12,
    )
    normal_style = styles["Normal"]

    elements = []

    logo = create_omksm_logo(size=66)
    header_text = [
        Paragraph("OM KSM FRUITS &amp; VEGETABLES", title_style),
        Paragraph(
            "Fresh Farm Produce | Jaipur, Rajasthan (302026)<br/>"
            "Phone: +91 90575 55576 | Email: omksm2019@gmail.com | Web: omksm.com",
            subtitle_style,
        ),
    ]
    header_table = Table([[logo, header_text]], colWidths=[1.05 * inch, 5.95 * inch])
    header_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LINEBELOW", (0, 0), (-1, -1), 1.5, colors.HexColor("#0d5c36")),
            ]
        )
    )
    elements.append(header_table)
    elements.append(Spacer(1, 12))

    invoice_no = extract_invoice_no(order)
    order_time = str(order.get("time") or datetime.now().strftime("%d/%m/%Y, %I:%M %p"))
    cust_name = str(order.get("name") or "Customer")
    cust_phone = str(order.get("phone") or "N/A")
    cust_address = str(order.get("address") or "N/A")
    total_val = order.get("total", 0)
    try:
        total_num = float(total_val)
        total_str = f"Rs. {int(total_num) if total_num.is_integer() else round(total_num, 2)}"
    except (ValueError, TypeError):
        total_str = f"Rs. {total_val}"

    info_data = [
        [Paragraph(f"<b>Invoice No:</b> {invoice_no}", normal_style), Paragraph(f"<b>Date/Time:</b> {order_time}", normal_style)],
        [Paragraph(f"<b>Customer Name:</b> {cust_name}", normal_style), Paragraph(f"<b>Mobile:</b> {cust_phone}", normal_style)],
        [Paragraph(f"<b>Delivery Address:</b> {cust_address}", normal_style), Paragraph("<b>Payment Mode:</b> Cash on Delivery (COD)", normal_style)],
    ]
    info_table = Table(info_data, colWidths=[3.5 * inch, 3.5 * inch])
    info_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f4fbea")),
                ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#84c225")),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#d1fae5")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ]
        )
    )
    elements.append(info_table)
    elements.append(Spacer(1, 14))

    elements.append(Paragraph("Order Summary", section_style))
    item_rows = parse_item_lines(order.get("itemsMultiline", ""), order.get("items", ""))

    table_data = [["Item Name", "Quantity / Weight", "Amount"]]
    for idx, (name, qty, amt) in enumerate(item_rows, start=1):
        table_data.append([Paragraph(f"{idx}. {name}", normal_style), qty, amt])

    if not item_rows:
        table_data.append(["No items listed", "-", "-"])

    table_data.append(["", Paragraph("<b>TOTAL (COD)</b>", normal_style), Paragraph(f"<b>{total_str}</b>", normal_style)])

    items_table = Table(table_data, colWidths=[3.8 * inch, 1.7 * inch, 1.5 * inch])
    items_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0d5c36")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 10),
                ("ALIGN", (1, 0), (-1, -1), "CENTER"),
                ("ALIGN", (2, 1), (2, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, colors.HexColor("#f8fafc")]),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#e6f5cf")),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    elements.append(items_table)
    elements.append(Spacer(1, 18))

    policy_content = [
        Paragraph("Return &amp; Refund Policy", policy_title_style),
        Paragraph(
            "&bull; Orders placed before 5:00 PM IST will be delivered the morning by 10:00 AM IST. "
            "Please ensure that someone is available to receive the delivery.<br/>"
            "&bull; No refunds, cancellations, or re-deliveries will be provided if the customer is unavailable, "
            "the delivery address is incorrect, the premises are locked, the customer's phone is unreachable, "
            "or the delivery is refused.",
            policy_body_style,
        ),
    ]
    policy_table = Table([[policy_content]], colWidths=[7.0 * inch])
    policy_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#cbd5e1")),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ]
        )
    )
    elements.append(policy_table)
    elements.append(Spacer(1, 14))

    elements.append(
        Paragraph(
            "Thank you for shopping with OM KSM Fruits &amp; Vegetables! Fresh, chemical-free farm produce delivered across Jaipur.",
            ParagraphStyle("FooterNote", parent=styles["Normal"], fontSize=8.5, textColor=colors.HexColor("#6b7280"), alignment=1),
        )
    )

    doc.build(elements)
    buffer.seek(0)
    return buffer


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/api/products", methods=["GET"])
def get_products():
    saved = load_saved_products()
    response = make_response(
        jsonify({
            "products": saved if saved is not None else [],
            "limit": MAX_PRODUCTS_LIMIT,
        })
    )
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


@app.route("/api/products", methods=["POST"])
def save_products():
    try:
        payload = request.get_json(force=True, silent=True) or {}
        products_list = payload.get("products")
        if not isinstance(products_list, list):
            return jsonify({"error": "Invalid products list"}), 400
        saved_count = save_products_to_file(products_list)
        return jsonify({
            "status": "ok",
            "count": saved_count,
            "limit": MAX_PRODUCTS_LIMIT,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/download-bill-pdf", methods=["POST"])
def download_bill_pdf():
    try:
        order_data = request.get_json(force=True, silent=True) or {}
        if not order_data:
            return jsonify({"error": "Order data missing hai."}), 400

        pdf_buffer = build_invoice_pdf(order_data)
        raw_inv = extract_invoice_no(order_data)
        safe_no = re.sub(r"[^A-Za-z0-9_-]", "", raw_inv) or "OMKSM-BILL"

        return send_file(
            pdf_buffer,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"{safe_no}.pdf",
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
