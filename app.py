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

app = Flask(__name__)

PRODUCTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "products.json")


def load_saved_products():
    """Load products from products.json if present; return None if not saved yet."""
    if os.path.exists(PRODUCTS_FILE):
        try:
            with open(PRODUCTS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list) and len(data) > 0:
                    return data
        except Exception:
            pass
    return None


def save_products_to_file(products_list):
    """Persist updated products list to products.json."""
    with open(PRODUCTS_FILE, "w", encoding="utf-8") as f:
        json.dump(products_list, f, ensure_ascii=False, indent=2)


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
    """Generate a clean A4 PDF invoice in memory."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=36,
        leftMargin=36,
        topMargin=36,
        bottomMargin=36,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "OmksmTitle",
        parent=styles["Heading1"],
        fontSize=20,
        textColor=colors.HexColor("#0d5c36"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "OmksmSub",
        parent=styles["Normal"],
        fontSize=10,
        textColor=colors.HexColor("#4b5563"),
        spaceAfter=12,
    )
    section_style = ParagraphStyle(
        "SectionHead",
        parent=styles["Heading3"],
        fontSize=11,
        textColor=colors.HexColor("#0d5c36"),
        spaceBefore=10,
        spaceAfter=6,
    )
    normal_style = styles["Normal"]

    elements = []

    elements.append(Paragraph("OM KSM FRUITS & VEGETABLES", title_style))
    elements.append(
        Paragraph(
            "Fresh Farm Produce | Jaipur, Rajasthan (302026) | Phone: +91 90575 55576 | Email: omksm2019@gmail.com",
            subtitle_style,
        )
    )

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
    elements.append(Spacer(1, 20))

    elements.append(
        Paragraph(
            "Thank you for shopping with OM KSM Fruits & Vegetables! Fresh, chemical-free farm produce delivered across Jaipur.",
            ParagraphStyle("FooterNote", parent=styles["Normal"], fontSize=9, textColor=colors.HexColor("#6b7280")),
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
    response = make_response(jsonify({"products": saved if saved is not None else []}))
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
        save_products_to_file(products_list)
        return jsonify({"status": "ok", "count": len(products_list)})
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
