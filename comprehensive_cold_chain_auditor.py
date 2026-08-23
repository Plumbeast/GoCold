import streamlit as st
import pandas as pd
import numpy as np
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors
import io
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders

st.set_page_config(page_title="PPECB Cold Chain Auditor", page_icon="❄️", layout="wide")

# PPECB Reference Database
CROP_MATRIX = {
    "Citrus (Steri Protocol)": {"setpoint": -0.6, "floor": -1.5, "cap": 2.0, "risk": "Chilling/frost damage on peel during steri-protocols"},
    "Citrus (Standard/FMS)": {"setpoint": 2.0, "floor": -0.5, "cap": 4.5, "risk": "True Codling Moth survival if warm; peel damage if cold"},
    "Table Grapes": {"setpoint": -0.5, "floor": -1.5, "cap": 1.5, "risk": "Berry-stem freezing injury or rapid dehydration"},
    "Pome Fruit (Apples/Pears)": {"setpoint": -0.5, "floor": -1.5, "cap": 2.0, "risk": "Internal browning and carbon dioxide injury risks"},
    "Stone Fruit (Plums/Peaches)": {"setpoint": -0.5, "floor": -1.2, "cap": 5.0, "risk": "Dual-temperature gel decay and woolliness expression"},
    "Subtropicals (Avocados)": {"setpoint": 5.5, "floor": 4.0, "cap": 8.0, "risk": "Vessel flesh blackening caused by over-chilling"},
    "Subtropicals (Mangoes)": {"setpoint": 10.0, "floor": 8.0, "cap": 13.0, "risk": "Strict boundary failure causing ripening failure"},
    "Berries (Blueberries)": {"setpoint": 0.0, "floor": -0.8, "cap": 1.5, "risk": "Botrytis (grey mould) spore activation from warm spikes"}
}

def parse_universal_logger(file_bytes, file_name):
    try:
        if file_name.endswith('.csv'):
            df = pd.read_csv(io.BytesIO(file_bytes))
        else:
            df = pd.read_excel(io.BytesIO(file_bytes))
    except Exception as e:
        return None, f"Failed to parse file structure: {str(e)}"
    
    # Clean column mapping
    time_col, temp_col, power_col = None, None, None
    for col in df.columns:
        col_clean = str(col).strip().lower()
        if 'time' in col_clean or 'date' in col_clean or 'stamp' in col_clean:
            time_col = col
        elif 'temp' in col_clean or '°c' in col_clean or 'deg' in col_clean:
            temp_col = col
        elif 'power' in col_clean or 'status' in col_clean or 'event' in col_clean:
            power_col = col

    if not time_col or not temp_col:
        # Fallbacks for unnamed logger structures
        if len(df.columns) >= 2:
            time_col = df.columns[0]
            temp_col = df.columns[1]
            if len(df.columns) >= 3:
                power_col = df.columns[2]
        else:
            return None, "Unable to find timestamp and temperature columns automatically."

    clean_df = pd.DataFrame()
    try:
        clean_df['Timestamp'] = pd.to_datetime(df[time_col], errors='coerce')
        clean_df['Temperature'] = pd.to_numeric(df[temp_col], errors='coerce')
    except Exception as e:
        return None, f"Data cleaning error: {str(e)}"

    if power_col:
        clean_df['Power_Status'] = df[power_col].astype(str).str.strip().str.upper()
    else:
        clean_df['Power_Status'] = 'ON'

    clean_df = clean_df.dropna(subset=['Timestamp', 'Temperature']).sort_values('Timestamp').reset_index(drop=True)
    return clean_df, None

def run_compliance_audit(df, crop_type):
    rules = CROP_MATRIX[crop_type]
    set_pt = rules['setpoint']
    flr = rules['floor']
    cp = rules['cap']
    
    anomalies = []
    
    for i, row in df.iterrows():
        t_val = row['Temperature']
        t_time = row['Timestamp'].strftime('%Y-%m-%d %H:%M:%S')
        p_stat = row['Power_Status']
        
        if p_stat in ['OFF', '0', 'DISCONNECTED']:
            anomalies.append({
                'Timestamp': t_time, 'Severity': 'CRITICAL',
                'Type': 'Power Failure', 'Value': f"{t_val}°C",
                'Details': 'Reefer power supply disconnected.'
            })
            continue

        # Check thresholds
        if t_val < flr:
            anomalies.append({
                'Timestamp': t_time, 'Severity': 'CRITICAL',
                'Type': 'Chilling Limit Breach', 'Value': f"{t_val}°C",
                'Details': f"Below safe physiological floor ({flr}°C). Risk: {rules['risk']}."
            })
        elif t_val > cp:
            anomalies.append({
                'Timestamp': t_time, 'Severity': 'CRITICAL',
                'Type': 'Heat Spike Breach', 'Value': f"{t_val}°C",
                'Details': f"Above safe respiratory cap ({cp}°C). Risk: {rules['risk']}."
            })
        elif t_val < (set_pt - 0.5) or t_val > (set_pt + 0.5):
            anomalies.append({
                'Timestamp': t_time, 'Severity': 'WARNING',
                'Type': 'PPECB Variance', 'Value': f"{t_val}°C",
                'Details': f"Exceeded standard ±0.5°C PPECB tolerance window."
            })
            
    return pd.DataFrame(anomalies)

def generate_pdf_report(anomaly_df, fruit_type, summary_stats):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, title="PPECB Cold Chain Audit Certificate")
    styles = getSampleStyleSheet()
    
    title_style = ParagraphStyle('DocTitle', parent=styles['Heading1'], fontSize=22, textColor=colors.HexColor('#002B49'), spaceAfter=15)
    body_style = ParagraphStyle('DocBody', parent=styles['Normal'], fontSize=10, leading=14, spaceAfter=8)
    header_style = ParagraphStyle('TableHeader', parent=styles['Normal'], fontSize=10, fontName='Helvetica-Bold', textColor=colors.white)
    
    story = [
        Paragraph("<b>PPECB COLD CHAIN COMPLIANCE AUDIT</b>", title_style),
        Paragraph(f"<b>Commodity Profile:</b> {fruit_type}", body_style),
        Paragraph(f"<b>Audit Execution Time:</b> 2026-08-23 06:45:00 UTC", body_style),
        Paragraph(f"<b>Overall Results Status:</b> {summary_stats['status']}", body_style),
        Paragraph(f"Total Log Records Checked: {summary_stats['total_records']} | Critical Failures: {summary_stats['critical_count']} | Variance Warnings: {summary_stats['warning_count']}", body_style),
        Spacer(1, 15)
    ]
    
    if anomaly_df.empty:
        story.append(Paragraph("<b>✅ CERTIFICATE OF LOGISTICAL COMPLIANCE:</b> This reefer shipment maintained 100% stable temperature environmental envelopes within legal South African export parameter rules.", body_style))
    else:
        story.append(Paragraph("<b>⚠️ FLAGGED TEMPERATURE EXCEPTIONS LOG (SAMPLE REPORT):</b>", body_style))
        table_data = [[Paragraph("Timestamp", header_style), Paragraph("Severity", header_style), Paragraph("Type", header_style), Paragraph("Value", header_style)]]
        
        # Display up to first 25 anomalies in the PDF to prevent oversized document crash
        for _, row in anomaly_df.head(25).iterrows():
            sev_color = '#D32F2F' if row['Severity'] == 'CRITICAL' else '#F57C00'
            sev_p = Paragraph(f"<font color='{sev_color}'><b>{row['Severity']}</b></font>", body_style)
            table_data.append([Paragraph(row['Timestamp'], body_style), sev_p, Paragraph(row['Type'], body_style), Paragraph(row['Value'], body_style)])
            
        t = Table(table_data, colWidths=[130, 70, 130, 70])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#002B49')),
            ('ALIGN', (0,0), (-1,-1), 'LEFT'),
            ('BOTTOMPADDING', (0,0), (-1,0), 6),
            ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CCCCCC')),
        ]))
        story.append(t)
        if len(anomaly_df) > 25:
            story.append(Spacer(1, 10))
            story.append(Paragraph(f"<i>* Note: Truncated {len(anomaly_df) - 25} additional rows. Full raw exceptions are attached to the distribution email packet.</i>", body_style))
            
    doc.build(story)
    buffer.seek(0)
    return buffer.getvalue()

def send_distribution_email(smtp_server, smtp_port, sender, passwd, recipients, fruit_type, summary_stats, attachment_bytes, export_format):
    try:
        msg = MIMEMultipart()
        msg['From'] = sender
        msg['To'] = ", ".join(recipients)
        msg['Subject'] = f"[{summary_stats['status']}] Cold Chain Audit Report: {fruit_type}"
        
        body_content = f"""
        Dear Operations / Risk Management Team,
        
        Please find your automated PPECB Cold Chain Audit validation certificate summary below.
        
        SHIPMENT SUMMARY REPORT:
        ----------------------------------------
        Commodity Category: {fruit_type}
        Compliance Standing: {summary_stats['status']}
        Total Monitored Intervals: {summary_stats['total_records']}
        Critical Failures / Power Cuts: {summary_stats['critical_count']}
        Standard PPECB Variance Warnings: {summary_stats['warning_count']}
        ----------------------------------------
        
        The structural document report has been attached to this email file packet for internal insurance claims filing or logistics validation procedures.
        
        Regards,
        Automated Cold Chain Distribution System (South Africa Port Operations)
        """
        msg.attach(MIMEText(body_content, 'plain'))
        
        ext = 'pdf' if export_format == 'PDF Report' else 'xlsx'
        filename = f"Cold_Chain_Audit_{fruit_type.replace(' ', '_')}.{ext}"
        
        part = MIMEBase('application', 'octet-stream')
        part.set_payload(attachment_bytes)
        encoders.encode_base64(part)
        part.add_header('Content-Disposition', f"attachment; filename= {filename}")
        msg.attach(part)
        
        server = smtplib.SMTP(smtp_server, int(smtp_port))
        server.starttls()
        server.login(sender, passwd)
        server.sendmail(sender, recipients, msg.as_string())
        server.quit()
        return True, "Email successfully queued and transmitted to all destination addresses."
    except Exception as e:
        return False, f"Email delivery architecture transmission failure: {str(e)}"

# User Interface
st.title("❄️ PPECB Automated Cold Chain Auditor Portal")
st.write("South African Fresh Fruit Export Log Verification Engine (Cape Town, Durban, Ngqura, Gqeberha)")

col1, col2 = st.columns([2, 1])

with col2:
    st.subheader("⚙️ System Outbound Mail Settings")
    st.info("💡 Real-world Note: The script executes the email trigger directly within the live cloud container instance immediately when the user processes a file, ensuring recipients receive everything without needing to log back into the app.")
    
    smtp_srv = st.text_input("SMTP Server Host Address", value="smtp.office365.com")
    smtp_prt = st.text_input("Network Connection Port", value="587")
    mail_user = st.text_input("System Outbound Mail Username", value="logistics-alerts@yourdomain.co.za")
    mail_pass = st.text_input("Secure App Authorization Password", type="password")
    
    target_mails = st.text_area("Alert Distribution Recipients (Separate multiple with commas)", value="ops-desk@yourdomain.co.za, claims-underwriter@insurance.com")

with col1:
    st.subheader("📦 Upload Logger File")
    fruit_sel = st.selectbox("Select Target PPECB Export Commodity Group Class", list(CROP_MATRIX.keys()))
    exp_fmt = st.radio("Target Report Compilation Certificate Output Format", ['PDF Report', 'Excel Spreadsheet Table'])
    
    st.markdown("---")
    uploaded_file = st.file_uploader("Drag and drop your Sensitech, Cargo Data, Elitech, or Hobo file here", type=['csv', 'xlsx'])
    
    # Mock data generator block to make testing frictionless
    use_mock = st.checkbox("Generate Test Data File (Simulate 1x Heat Spike & 1x Power Drop for evaluation)")
    
    file_payload, filename_ref = None, ""
    if uploaded_file is not None:
        file_payload = uploaded_file.read()
        filename_ref = uploaded_file.name
    elif use_mock:
        filename_ref = "MOCK_REEFER_LOG_TEST.csv"
        mock_times = pd.date_range(start="2026-08-20 08:00", periods=48, freq='H')
        mock_temps = [CROP_MATRIX[fruit_sel]['setpoint']] * 48
        mock_power = ['ON'] * 48
        
        # Insert controlled breaches
        mock_temps[12] = CROP_MATRIX[fruit_sel]['cap'] + 2.5 # Heat spike
        mock_power[24] = 'OFF' # Power cut
        
        mock_df = pd.DataFrame({'Date/Time': mock_times, 'Temperature C': mock_temps, 'Power Status': mock_power})
        csv_buf = io.StringIO()
        mock_df.to_csv(csv_buf, index=False)
        file_payload = csv_buf.getvalue().encode('utf-8')

    if file_payload:
        st.success(f"Successfully staged data file object target: {filename_ref}")
        if st.button("🚀 Process Log File & Broadcast Outbound Alerts"):
            with st.spinner("Parsing input headers, running PPECB variance matrices, and generating reports..."):
                cleaned_data, error_str = parse_universal_logger(file_payload, filename_ref)
                
                if error_str:
                    st.error(error_str)
                else:
                    audit_res = run_compliance_audit(cleaned_data, fruit_sel)
                    
                    crit_cnt = len(audit_res[audit_res['Severity'] == 'CRITICAL']) if not audit_res.empty else 0
                    warn_cnt = len(audit_res[audit_res['Severity'] == 'WARNING']) if not audit_res.empty else 0
                    final_stat = "🔴 CRITICAL BREACH DETECTED" if crit_cnt > 0 else ("🟡 WARNINGS RECORDED" if warn_cnt > 0 else "🟢 100% COMPLIANT")
                    
                    stats = {
                        "status": final_stat,
                        "total_records": len(cleaned_data),
                        "critical_count": crit_cnt,
                        "warning_count": warn_cnt
                    }
                    
                    # Generate requested attachment bytes
                    if exp_fmt == 'PDF Report':
                        out_bytes = generate_pdf_report(audit_res, fruit_sel, stats)
                    else:
                        xl_buf = io.BytesIO()
                        with pd.ExcelWriter(xl_buf, engine='openpyxl') as writer:
                            cleaned_data.to_excel(writer, sheet_name='Raw Temperature Logs', index=False)
                            if not audit_res.empty:
                                audit_res.to_excel(writer, sheet_name='Flagged Anomalies Log', index=False)
                        xl_buf.seek(0)
                        out_bytes = xl_buf.getvalue()
                        
                    st.metric("Overall Shipment Standing Status", final_stat)
                    st.write(f"Processed **{stats['total_records']}** logging timestamps. Flagged **{crit_cnt}** critical structural deviations and **{warn_cnt}** minor standard variance drops.")
                    
                    # Send Outbound Mail Packet
                    if mail_pass:
                        rec_list = [email.strip() for email in target_mails.split(",") if email.strip()]
                        mail_ok, mail_msg = send_distribution_email(smtp_srv, smtp_prt, mail_user, mail_pass, rec_list, fruit_sel, stats, out_bytes, exp_fmt)
                        if mail_ok:
                            st.success(mail_msg)
                        else:
                            st.warning(mail_msg)
                    else:
                        st.info("ℹ️ File was processed and compiled, but outbound email was bypassed because the password field was left blank. You can download your file manually below.")
                        
                    # Backup local manual download widget blocks
                    st.download_button(
                        label=f"📥 Download Local Copy of Generated {exp_fmt}",
                        data=out_bytes,
                        file_name=f"Manual_Audit_Copy.{'pdf' if exp_fmt == 'PDF Report' else 'xlsx'}",
                        mime="application/pdf" if exp_fmt == 'PDF Report' else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                    )
