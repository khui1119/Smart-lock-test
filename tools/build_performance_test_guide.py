from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


OUTPUT = Path(__file__).resolve().parents[1] / "docs" / "智能锁性能测试项目说明.docx"
BLUE = RGBColor(46, 116, 181)
DARK_BLUE = RGBColor(31, 77, 120)
GRAY_FILL = "E8EEF5"


def set_font(run, size=11, bold=False, color=None):
    run.font.name = "Microsoft YaHei"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    run._element.rPr.rFonts.set(qn("w:ascii"), "Calibri")
    run.font.size = Pt(size)
    run.bold = bold
    if color:
        run.font.color.rgb = color


def shade(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def set_cell_text(cell, text, bold=False, fill=None):
    cell.text = ""
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(0)
    run = p.add_run(text)
    set_font(run, 9.5, bold)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    if fill:
        shade(cell, fill)


def set_table_widths(table, widths):
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for row in table.rows:
        for cell, width in zip(row.cells, widths):
            cell.width = Inches(width)
            tc_pr = cell._tc.get_or_add_tcPr()
            tc_w = tc_pr.find(qn("w:tcW"))
            if tc_w is None:
                tc_w = OxmlElement("w:tcW")
                tc_pr.append(tc_w)
            tc_w.set(qn("w:w"), str(int(width * 1440)))
            tc_w.set(qn("w:type"), "dxa")


def heading(doc, text, level):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(14 if level == 1 else 9)
    p.paragraph_format.space_after = Pt(5)
    run = p.add_run(text)
    set_font(run, 16 if level == 1 else 12.5, True, BLUE if level == 1 else DARK_BLUE)
    return p


def para(doc, text, bold_prefix=None):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.line_spacing = 1.2
    if bold_prefix and text.startswith(bold_prefix):
        run = p.add_run(bold_prefix)
        set_font(run, 10.5, True)
        run = p.add_run(text[len(bold_prefix):])
        set_font(run, 10.5)
    else:
        set_font(p.add_run(text), 10.5)
    return p


def bullet(doc, text):
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.line_spacing = 1.15
    set_font(p.add_run(text), 10.2)


def test_section(doc, number, name, purpose, method, metrics, notes):
    heading(doc, f"{number}. {name}", 2)
    para(doc, "测试什么：" + purpose, "测试什么：")
    para(doc, "具体怎么测：" + method, "具体怎么测：")
    para(doc, "重点查看：" + metrics, "重点查看：")
    para(doc, "注意：" + notes, "注意：")


def add_summary_table(doc, rows):
    table = doc.add_table(rows=1, cols=3)
    table.style = "Table Grid"
    table.rows[0].cells[0].text = "测试项"
    table.rows[0].cells[1].text = "主要验证内容"
    table.rows[0].cells[2].text = "核心输出"
    for cell in table.rows[0].cells:
        set_cell_text(cell, cell.text, True, GRAY_FILL)
    for row in rows:
        cells = table.add_row().cells
        for cell, value in zip(cells, row):
            set_cell_text(cell, value)
    set_table_widths(table, [1.55, 3.25, 1.7])


def build():
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    section = doc.sections[0]
    section.top_margin = section.bottom_margin = Inches(0.75)
    section.left_margin = section.right_margin = Inches(0.8)
    section.header_distance = Inches(0.3)
    section.footer_distance = Inches(0.3)
    normal = doc.styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    normal.font.size = Pt(10.5)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(4)
    set_font(p.add_run("智能锁测试平台性能测试项目说明"), 20, True, DARK_BLUE)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(14)
    set_font(p.add_run("WiFi 性能测试 6 项 + 蓝牙性能测试 5 项"), 10.5, False, RGBColor(89, 89, 89))

    heading(doc, "使用前提", 1)
    for item in [
        "WiFi 测试在电脑侧执行 Ping 或 iperf；测试对象是锁所在网络链路和锁端服务能力。",
        "所有 WiFi 项均填写“锁端 WiFi SSID”。平台通过已连接的 BLE 门锁执行 WiFi 扫描，在开始和结束阶段读取该 SSID 的锁端 RSSI。未建立 BLE 会话、SSID 不匹配或锁未返回扫描列表时，报告会写明未采集原因。",
        "TCP/UDP 测试需要锁端或对应网络设备已启动 iperf2 服务；TCP、UDP 单项报告还需粘贴设备端输出，才可补齐接收侧统计。",
        "蓝牙性能测试由 ESP32-S3 作为 BLE Central 执行。须选择 COM 口、填写锁的 SN/名称和认证密钥，然后先连接 ESP32。",
        "蓝牙压力和链路参数组合压力测试会按既有安全轮询序列包含开锁、落锁操作；应只在确认安全的测试门锁环境执行。",
    ]:
        bullet(doc, item)

    heading(doc, "一、WiFi 性能测试（6 项）", 1)
    add_summary_table(doc, [
        ("Ping", "基础可达性、时延、丢包", "最小/平均/P95/最大时延、丢包率、锁端 WiFi RSSI"),
        ("WiFi 稳定性与 MQTT 长连接", "长时间网络与设备-Broker 会话稳定性", "Ping、getConfig RTT/丢失、锁与 Broker 断连/重连、RSSI"),
        ("TCP 吞吐", "可靠传输带宽", "电脑发送吞吐、设备接收吞吐、锁端 WiFi RSSI"),
        ("UDP 吞吐、抖动与丢包", "实时传输带宽和报文质量", "吞吐、抖动、丢包、锁端 WiFi RSSI"),
        ("WiFi 压力", "TCP 满载时网络质量", "TCP 吞吐 + Ping 时延/丢包 + RSSI"),
        ("MQTT 消息堵塞压测", "高网络负载下 MQTT getConfig 服务能力", "TCP/Ping + MQTT RTT/丢失 + RSSI"),
    ])
    test_section(doc, 1, "Ping 时延与丢包", "检查电脑到目标 IP 的连通性、往返时延和丢包，作为网络基线。", "按设置的包长和次数执行 Windows ping；每个应答记录时延，超时计为丢包。测试开始、结束各通过 BLE 让锁扫描一次指定 SSID。", "最小、平均、P95、最大时延；收发包数；丢包率；锁端 WiFi RSSI 最小/平均/最大。P95 表示 95% 的有效包时延不高于该值。", "目标 IP 通常为网关或稳定的局域网服务器；它不是锁本身的协议连通性测试。")
    test_section(doc, 2, "WiFi 稳定性与 MQTT 长连接", "检查长时间运行时，网络基础连通性、锁与 MQTT Broker 的连接状态，以及 getConfig 查询能力。", "持续 Ping 目标 IP；电脑同时保持到 Broker 的长连接并定时向锁下发只读 getConfig。平台按设备上报的连接/断开事件统计锁与 Broker 的断连、重连；电脑自身 MQTT 断开不计入锁断开次数。", "Ping 平均/P95/丢包；MQTT getConfig 平均/P95 RTT、丢失率；锁与 Broker 断开次数、重连次数；锁端 WiFi RSSI。", "锁一直保持 Broker 连接且无连接/断开上报时，断连/重连计数为 0 属于正常；若 MQTT 初始连接失败，测试应停止，不继续下发查询。")
    test_section(doc, 3, "TCP 吞吐", "测量可靠传输模式下可持续传输速率，观察带宽是否满足预期。", "电脑运行 iperf2 TCP 客户端，向目标 IP/端口持续发送；可设置并行连接数和统计间隔。设备端应运行 iperf2 TCP 服务并把接收结果粘贴到平台。", "电脑侧平均/峰值吞吐、发送数据量；设备侧接收时长/数据量/平均吞吐；锁端 WiFi RSSI。", "TCP 会自动重传，适合看可靠传输能力；并行连接数越大，负载越高。")
    test_section(doc, 4, "UDP 吞吐、抖动与丢包", "测量实时传输条件下的带宽、时延波动和丢包，更容易暴露无线干扰或缓冲不足。", "电脑运行 iperf2 UDP 客户端，以设置的目标带宽、时长和统计间隔发送；设备端运行 UDP 服务并粘贴接收侧统计。", "平均/峰值吞吐、抖动、丢失报文和丢包率、设备侧接收统计、锁端 WiFi RSSI。", "UDP 不重传。目标带宽设置过高会主动制造拥塞；应结合吞吐、抖动和丢包一起判断。")
    test_section(doc, 5, "WiFi 压力测试", "验证 TCP 大流量占用网络时，Ping 时延和丢包是否恶化。", "并行启动 iperf2 TCP 客户端与 Ping：TCP 持续占用带宽，Ping 按设定包长和次数检测实时网络质量。", "TCP 平均/峰值吞吐；Ping 平均时延、丢包率；锁端 WiFi RSSI。", "本项不发送开锁、落锁、重启或配网命令，只评估 WiFi 网络负载下的链路表现。")
    test_section(doc, 6, "MQTT 消息堵塞压测", "验证高 TCP 网络负载下，锁对 MQTT 只读 getConfig 的响应时延和丢失情况。", "在 TCP iperf 压力与 Ping 同时运行时，电脑连接 Broker，使用随机 Client ID 按设置数量、间隔和并发窗口持续发送 getConfig；使用 serialNo 对应答。", "MQTT 发送/应答数、平均/P95/最大 RTT、丢失率；同时记录 TCP 吞吐、Ping 指标和锁端 WiFi RSSI。", "只有电脑已成功连接 Broker 后才会继续；此项只发送 getConfig，不改变门锁配置。")

    heading(doc, "二、蓝牙性能测试（5 项）", 1)
    add_summary_table(doc, [
        ("连接时长", "一次完整 BLE 建链耗时", "扫描、连接、发现、订阅、认证、查询、总时长、RSSI"),
        ("连接稳定性", "已连接状态的长期稳定性", "心跳成功/失败、断链/重连、RSSI、RTT"),
        ("循环连接断开", "重复建链和主动断开可靠性", "成功/失败轮数、平均连接时长"),
        ("蓝牙压力", "响应驱动连续业务读写压力", "RTT、丢包、吞吐、RSSI、断链、重连"),
        ("BLE 链路参数组合压力测试", "MTU/连接间隔组合下的压力表现", "20 组对比、RTT、失败率、RSSI、断链"),
    ])
    test_section(doc, 1, "蓝牙连接时长", "测量 ESP32 从发现目标锁到完成可用业务连接所需时间，定位建链慢发生在哪一阶段。", "每个样本依次执行：扫描发现目标、建立连接、服务/特征发现、订阅 Notify、随机数认证、状态查询。可设置连续样本数，报告使用成功样本平均值。", "扫描发现、建立连接、扫描到连接成功、服务发现、订阅通知、认证、状态查询 RTT、总连接时长；扫描 RSSI。", "适合固定距离下建立基线；测试前确保锁可被广播发现且认证密钥正确。")
    test_section(doc, 2, "蓝牙连接稳定性", "验证保持 BLE 连接一段时间后的心跳可靠性、RSSI 漂移和断线恢复能力。", "完成连接和认证后，ESP32 按心跳间隔执行状态查询，并按 RSSI 采样间隔读取连接 RSSI；可选择断线后自动重连。", "心跳成功/失败、失败率、查询 RTT、断线次数、重连次数、RSSI 最小/平均/最大。", "用于 30/60 分钟长稳观察；移动、遮挡、低功耗状态都会影响结果，应记录测试场景。")
    test_section(doc, 3, "循环连接断开", "验证重复扫描、连接、认证、查询、断开流程是否稳定，发现资源泄漏或偶发连接失败。", "按设定轮数重复执行完整建链流程，完成状态查询后由 ESP32 主动断开，等待冷却时间再开始下一轮；失败可按设置重试。", "请求轮数、成功/失败轮数、失败率、平均连接总时长及各阶段平均时长。", "这是主动断开测试；关注连续多轮后失败是否增多。")
    test_section(doc, 4, "蓝牙压力测试", "验证 BLE 链路在连续响应驱动业务轮询下的稳定性与性能上限。", "完成认证后按安全轮询序列发送：全配置查询、设备信息、白名单增/删/查、开锁、设备信息、落锁。每收到完整 Notify 应答立即发送下一条，不固定等待；档位由 2s、1s、0.5s、0.25s 自适应递进，并在最高安全频率持续运行。", "查询发送/成功/失败、丢包率、平均/峰值 RTT、上下行吞吐、RSSI 最小/平均/最大、断链、重连耗时和连续重连失败次数。", "包含开锁和落锁，必须在专用测试锁、无人员通行风险的环境执行。小 MTU 或弱发射功率会提高传输压力。")
    test_section(doc, 5, "BLE 链路参数组合压力测试", "比较不同 MTU 与 BLE 连接间隔组合对连续业务压力的影响，寻找更稳定或更高性能的组合。", "自动遍历 MTU 23/64/128/256/512 字节与连接间隔 20/50/100/200 ms，共 20 组。每组完成独立连接后，运行与蓝牙压力测试相同的响应驱动轮询和自适应阶梯；每组单独保存结果。", "每组请求/实际 MTU、请求/实际连接间隔、成功/失败、失败率、RTT、吞吐、RSSI、断链与重连；报告输出组合对比表。", "MTU 23/64 会使大回包产生更多 ATT 分包，20 ms 间隔更接近链路上限。实际协商值可能低于请求值，应以报告“实际”值判断。")

    heading(doc, "结果判读建议", 1)
    for item in [
        "先看是否完成：连接失败、认证失败、Broker 未连接、未采集 RSSI 等属于执行条件问题，应先排除再比较性能数值。",
        "再看趋势：同一距离、同一 AP、同一锁版本下，RSSI 变差时 RTT 上升、丢包或断链增加通常具有相关性。",
        "WiFi RSSI 是锁通过 BLE 协议扫描自身看到的目标 SSID，不是电脑网卡信号；BLE RSSI 是 ESP32 与锁的连接 RSSI。两者单位均为 dBm，数值越接近 0，信号通常越强。",
        "报告阈值用于自动判定，不同距离、遮挡、低功耗模式和现场干扰应使用不同基线。建议先完成固定距离基线，再设定阈值。",
    ]:
        bullet(doc, item)

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_font(footer.add_run("智能锁测试平台 - 性能测试项目说明"), 8.5, False, RGBColor(120, 120, 120))
    doc.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    build()
