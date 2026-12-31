import os
import io
import re
import requests
from datetime import datetime
from xml.sax.saxutils import escape
from flask import Flask, render_template, request, jsonify
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

app = Flask(__name__)


def get_whatsapp_config():
    """Render Environment Variables se latest WhatsApp config read karta hai."""
    token = os.environ.get("WHATSAPP_TOKEN", "").strip()
    phone_id = os.environ.get("PHONE_NUMBER_ID", "").strip()
    version = os.environ.get("GRAPH_API_VERSION", "v21.0").strip()
    return token, phone_id, version


def normalize_indian_phone(raw_phone: str) -> str:
    """10-digit Indian mobile number ko Meta API format (91XXXXXXXXXX) mein convert karta hai."""
    digits = re.sub(r"\D", "", str(raw_phone or ""))
    if len(digits) == 10:
        return "91" + digits
    if len(digits) == 12 and digits.startswith("91"):
        return digits
    if len(digits) == 11 and digits.startswith("0"):
        return "91" + digits[1:]
    return digits


def safe_pdf_text(text) -> str:
    """ReportLab Paragraph ke liye safe text (₹ -> Rs., HTML chars escaped)."""
    cleaned = str(text or "").replace("₹", "Rs. ").replace("—", "-").replace("–", "-")
    return escape(cleaned)


def format_meta_error(data: dict) -> str:
    """Meta API ke common errors (190, 131030) ko clear message mein convert karta hai."""
    err = data.get("error", {}) if isinstance(data, dict) else {}
    code = err.get("code")
    msg = err.get("message", str(data))
    if code == 190:
        return (
            "Meta Access Token expire ya invalid hai (Error 190). "
            "Meta API Setup se naya token copy karke Render ke WHATSAPP_TOKEN mein update karein."
        )
    if code == 131030:
        return (
            "Ye number abhi Meta Test Mode ki 'To' allowed list mein added nahi hai (Error 131030). "
            "Pehle Meta API Setup ke 'To' dropdown mein is number ko verify karein, ya apna live sender number set karein."
        )
    return msg


def generate_invoice_pdf(order: dict) -> bytes:
    """Order details se clean PDF invoice generate karke bytes return karta hai."""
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
        "TitleStyle",
        parent=styles["Heading1"],
        fontSize=20,
        textColor=colors.HexColor("#0d5c36"),
        spaceAfter=4,
    )
    sub_style = ParagraphStyle(
        "SubStyle",
        parent=styles["Normal"],
        fontSize=9.5,
        textColor=colors.HexColor("#4b5563"),
        spaceAfter=10,
    )
    normal_style = ParagraphStyle(
        "NormalStyle",
        parent=styles["Normal"],
        fontSize=10,
        textColor=colors.HexColor("#1f2937"),
        leading=14,
    )
    bold_style = ParagraphStyle(
        "BoldStyle",
        parent=styles["Normal"],
        fontSize=10,
        fontName="Helvetica-Bold",
        textColor=colors.HexColor("#0d5c36"),
    )

    elements = []

    # Header
    elements.append(Paragraph("OM KSM FRUITS &amp; VEGETABLES", title_style))
    elements.append(
        Paragraph(
            "Fresh Farm Produce &bull; Jaipur, Rajasthan (302026) &bull; Email: omksm2019@gmail.com &bull; Ph: +91 90575 55576",
            sub_style,
        )
    )

    invoice_no = safe_pdf_text(order.get("invoiceNo") or "OMKSM-0001")
    order_time = safe_pdf_text(order.get("time") or datetime.now().strftime("%d/%m/%Y %I:%M %p"))
    cust_name = safe_pdf_text(order.get("name") or "Customer")
    phone_digits = re.sub(r"\D", "", str(order.get("phone") or ""))[-10:]
    cust_address = safe_pdf_text(order.get("address") or "")
    total_amt = safe_pdf_text(order.get("total") or 0)

    # Invoice & Customer Info Table
    info_data = [
        [
            Paragraph(f"<b>Invoice No:</b> {invoice_no}", normal_style),
            Paragraph(f"<b>Date / Time:</b> {order_time}", normal_style),
        ],
        [
            Paragraph(f"<b>Customer Name:</b> {cust_name}", normal_style),
            Paragraph(f"<b>Mobile:</b> +91 {phone_digits}", normal_style),
        ],
        [
            Paragraph(f"<b>Delivery Address:</b> {cust_address}", normal_style),
            Paragraph("<b>Payment Mode:</b> Cash on Delivery (COD)", normal_style),
        ],
    ]
    info_table = Table(info_data, colWidths=[270, 250])
    info_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f4fbea")),
                ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#84c225")),
                ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d9f99d")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ("LEFTPADDING", (0, 0), (-1, -1), 9),
                ("RIGHTPADDING", (0, 0), (-1, -1), 9),
            ]
        )
    )
    elements.append(info_table)
    elements.append(Spacer(1, 16))

    # Items Table
    items_multiline = order.get("itemsMultiline") or ""
    raw_items = [line.strip() for line in items_multiline.split("\n") if line.strip()]
    if not raw_items:
        raw_items_str = str(order.get("items") or "")
        raw_items_str = re.sub(r"^\[.*?\]\s*", "", raw_items_str)
        raw_items = [x.strip() for x in raw_items_str.split(",") if x.strip()]

    table_rows = [[
        Paragraph("<b>#</b>", bold_style),
        Paragraph("<b>Item Details (Name &amp; Weight)</b>", bold_style),
        Paragraph("<b>Amount</b>", bold_style),
    ]]

    for idx, line in enumerate(raw_items, start=1):
        if "=" in line:
            item_part, amt_part = line.rsplit("=", 1)
            item_part = safe_pdf_text(item_part.strip())
            amt_part = safe_pdf_text(amt_part.strip())
        else:
            item_part = safe_pdf_text(line)
            amt_part = "-"
        table_rows.append([
            Paragraph(str(idx), normal_style),
            Paragraph(item_part, normal_style),
            Paragraph(amt_part, normal_style),
        ])

    # Total Row
    table_rows.append([
        Paragraph("", normal_style),
        Paragraph("<b>TOTAL AMOUNT (COD)</b>", bold_style),
        Paragraph(f"<b>Rs. {total_amt}</b>", bold_style),
    ])

    items_table = Table(table_rows, colWidths=[35, 385, 100])
    items_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6f5cf")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#0d5c36")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#f8fafc")),
                ("ALIGN", (2, 0), (2, -1), "RIGHT"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    elements.append(items_table)
    elements.append(Spacer(1, 18))

    # Footer / Policy Note
    policy_text = (
        "<b>Return &amp; Delivery Policy:</b> Orders placed before 5:00 PM IST are delivered "
        "by 10:00 AM IST the next morning. Please ensure someone is available to receive "
        "the delivery. Thank you for shopping with OM KSM Fruits &amp; Vegetables!"
    )
    elements.append(Paragraph(policy_text, sub_style))

    doc.build(elements)
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes


@app.route("/")
def home():
    """Templates folder se index.html serve karta hai."""
    return render_template("index.html")


@app.route("/health")
def health():
    token, phone_id, version = get_whatsapp_config()
    return jsonify({
        "ok": True,
        "whatsapp_configured": bool(token and phone_id),
        "graph_api_version": version,
    })


@app.route("/api/send-whatsapp-pdf", methods=["POST"])
def send_whatsapp_pdf():
    """Order ka PDF invoice banakar Meta WhatsApp Business Cloud API se customer ko bhejta hai."""
    token, phone_id, version = get_whatsapp_config()
    if not token or not phone_id:
        return jsonify({
            "ok": False,
            "error": "WHATSAPP_TOKEN ya PHONE_NUMBER_ID environment variable set nahi hai."
        }), 500

    order = request.get_json(silent=True) or {}
    recipient = normalize_indian_phone(order.get("phone", ""))
    if not recipient or len(recipient) < 10:
        return jsonify({
            "ok": False,
            "error": "Valid customer mobile number nahi mila."
        }), 400

    invoice_no = re.sub(r"[^A-Za-z0-9_-]", "", str(order.get("invoiceNo") or "OMKSM-BILL"))
    filename = f"{invoice_no}.pdf"
    cust_name = order.get("name") or "Customer"
    total_amt = order.get("total") or 0

    try:
        # 1. PDF Generate karein
        pdf_bytes = generate_invoice_pdf(order)

        # 2. PDF ko Meta WhatsApp Media API par upload karein
        media_url = f"https://graph.facebook.com/{version}/{phone_id}/media"
        headers = {"Authorization": f"Bearer {token}"}
        files = {
            "file": (filename, pdf_bytes, "application/pdf"),
            "messaging_product": (None, "whatsapp"),
            "type": (None, "application/pdf"),
        }
        upload_resp = requests.post(media_url, headers=headers, files=files, timeout=30)
        upload_data = upload_resp.json()

        if upload_resp.status_code not in (200, 201) or "id" not in upload_data:
            return jsonify({
                "ok": False,
                "error": f"PDF upload failed: {format_meta_error(upload_data)}"
            }), 502

        media_id = upload_data["id"]

        # 3. Uploaded PDF ko customer ke WhatsApp number par send karein
        msg_url = f"https://graph.facebook.com/{version}/{phone_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "to": recipient,
            "type": "document",
            "document": {
                "id": media_id,
                "filename": filename,
                "caption": (
                    f"Namaste {cust_name}! Aapka OM KSM Fruits & Vegetables "
                    f"ka order invoice ({invoice_no}) - Total: Rs. {total_amt} (COD). "
                    f"Dhanyavaad!"
                ),
            },
        }
        msg_resp = requests.post(
            msg_url,
            headers={**headers, "Content-Type": "application/json"},
            json=payload,
            timeout=30,
        )
        msg_data = msg_resp.json()

        if msg_resp.status_code not in (200, 201):
            return jsonify({
                "ok": False,
                "error": f"WhatsApp send failed: {format_meta_error(msg_data)}"
            }), 502

        return jsonify({
            "ok": True,
            "message": f"PDF bill ({filename}) WhatsApp number +{recipient} par send ho gaya!",
            "media_id": media_id,
            "response": msg_data,
        })

    except Exception as e:
        return jsonify({
            "ok": False,
            "error": str(e)
        }), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)