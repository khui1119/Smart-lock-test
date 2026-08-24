from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


OUTPUT = Path(__file__).resolve().parents[1] / "docs" / "智能锁性能测试项目说明（简版）.docx"
BLUE = RGBColor(46, 116, 181)
DARK = RGBColor(31, 77, 120)


def font(run, size=10.5, bold=False, color=None):
    run.font.name = "Microsoft YaHei"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    run._element.rPr.rFonts.set(qn("w:ascii"), "Calibri")
    run._element.rPr.rFonts.set(qn("w:hAnsi"), "Calibri")
    run.font.size = Pt(size)
    run.bold = bold
    if color:
        run.font.color.rgb = color


def shade(cell, fill):
    props = cell._tc.get_or_add_tcPr()
    node = OxmlElement("w:shd")
    node.set(qn("w:fill"), fill)
    props.append(node)


def set_cell(cell, value, bold=False, fill=None):
    cell.text = ""
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.1
    font(p.add_run(value), 9, bold)
    if fill:
        shade(cell, fill)


def set_widths(table, widths):
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table_props = table._tbl.tblPr
    indent = OxmlElement("w:tblInd")
    indent.set(qn("w:w"), "120")
    indent.set(qn("w:type"), "dxa")
    table_props.append(indent)
    for row in table.rows:
        for cell, width in zip(row.cells, widths):
            cell.width = Inches(width)
            props = cell._tc.get_or_add_tcPr()
            width_node = props.find(qn("w:tcW"))
            if width_node is None:
                width_node = OxmlElement("w:tcW")
                props.append(width_node)
            width_node.set(qn("w:w"), str(round(width * 1440)))
            width_node.set(qn("w:type"), "dxa")


def title(doc, value):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(4)
    font(p.add_run(value), 20, True, DARK)


def heading(doc, value):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(14)
    p.paragraph_format.space_after = Pt(6)
    font(p.add_run(value), 14, True, BLUE)


def paragraph(doc, value):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(5)
    p.paragraph_format.line_spacing = 1.2
    font(p.add_run(value), 10.5)


def add_table(doc, rows):
    table = doc.add_table(rows=1, cols=4)
    table.style = "Table Grid"
    for cell, value in zip(table.rows[0].cells, ("测试项", "测试什么", "怎么测", "主要指标")):
        set_cell(cell, value, True, "E8EEF5")
    for row in rows:
        cells = table.add_row().cells
        for cell, value in zip(cells, row):
            set_cell(cell, value)
    set_widths(table, (1.35, 1.75, 2.35, 1.05))


def build():
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Inches(0.75)
    section.bottom_margin = Inches(0.75)
    section.left_margin = Inches(0.8)
    section.right_margin = Inches(0.8)
    section.header_distance = Inches(0.492)
    section.footer_distance = Inches(0.492)
    normal = doc.styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    normal.font.size = Pt(10.5)

    title(doc, "智能锁性能测试项目说明（简版）")
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(12)
    font(p.add_run("WiFi 性能测试 6 项 | BLE 性能测试 5 项"), 10, False, RGBColor(89, 89, 89))

    heading(doc, "使用前提")
    paragraph(doc, "WiFi 测试在电脑侧执行；BLE 测试由 ESP32-S3 作为 Central 执行。WiFi RSSI 由锁通过 BLE 扫描指定 SSID 获取，BLE RSSI 为 ESP32 与锁之间的连接信号。")
    paragraph(doc, "BLE 压力测试和 BLE 链路参数组合压力测试包含开锁、落锁，仅可用于确认安全的测试锁环境。")

    heading(doc, "WiFi 性能测试")
    add_table(doc, [
        ("Ping", "网络可达性和时延", "持续 Ping 指定 IP", "时延、丢包、WiFi RSSI"),
        ("WiFi 稳定性与 MQTT 长连接", "网络与锁-Broker 会话稳定性", "Ping + 周期 getConfig", "Ping、MQTT RTT/丢失、锁断连/重连、RSSI"),
        ("TCP 吞吐", "可靠传输带宽", "iperf2 TCP 持续发送", "吞吐、数据量、RSSI"),
        ("UDP 吞吐、抖动与丢包", "实时传输质量", "iperf2 UDP 持续发送", "吞吐、抖动、丢包、RSSI"),
        ("WiFi 压力", "满载网络下的链路质量", "TCP 压力与 Ping 并行", "吞吐、时延、丢包、RSSI"),
        ("MQTT 消息堵塞压测", "高负载下 MQTT 查询能力", "TCP/Ping 压力 + getConfig", "MQTT RTT/丢失、吞吐、RSSI"),
    ])

    heading(doc, "BLE 性能测试")
    add_table(doc, [
        ("连接时长", "完整建链耗时", "扫描、连接、认证、查询", "各阶段耗时、总时长、RSSI"),
        ("连接稳定性", "已连接状态的长期稳定性", "周期状态查询并采样 RSSI", "RTT、断链、重连、RSSI"),
        ("循环连接断开", "重复建链可靠性", "多轮连接、认证、查询、断开", "成功率、连接耗时、失败轮次"),
        ("蓝牙压力测试", "连续业务指令的链路上限", "完整应答后立即发送下一条轮询命令", "RTT、丢包、吞吐、RSSI、断链"),
        ("BLE 链路参数组合压力测试", "MTU/连接间隔组合差异", "5 档 MTU × 4 档连接间隔，共 20 组", "各组 RTT、失败率、RSSI、断链"),
    ])

    heading(doc, "结果判读")
    paragraph(doc, "先确认连接、认证、Broker 连接和 RSSI 是否采集成功，再比较时延、丢包、吞吐和断链趋势。RSSI 单位为 dBm，数值越接近 0 通常信号越强。")
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    font(footer.add_run("智能锁测试平台 - 性能测试说明"), 8.5, False, RGBColor(120, 120, 120))
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    build()
