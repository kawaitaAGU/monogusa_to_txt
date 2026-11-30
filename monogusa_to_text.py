import base64
import csv
import json
import re
import textwrap
import uuid
import io
import numpy as np
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm

def read_file(uploaded_file):
    raw = uploaded_file.getvalue()

    for enc in ["utf-8-sig", "utf-8", "cp932", "shift_jis"]:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass

    raise ValueError("文字コードを読み取れません。UTF-8のTXTまたはCSVで保存してください。")


def mask_name(name):
    name = re.sub(r"\s+", " ", name.strip())
    parts = name.split(" ")

    if len(parts) >= 2:
        return parts[0][0] + "****" + parts[1][-1]

    if len(name) >= 2:
        return name[0] + "****" + name[-1]

    return name


def normalize_lines(text):
    """Accept copied columns, CSV/TSV rows, blank lines and trailing backslashes."""
    lines = []
    for raw_line in text.lstrip("\ufeff").splitlines():
        line = raw_line.strip().rstrip("\\").strip()
        if not line:
            continue
        delimiter = "\t" if "\t" in line else ","
        for cell in next(csv.reader([line], delimiter=delimiter)):
            cell = cell.strip().rstrip("\\").strip()
            if cell:
                lines.append(cell)
    return lines


def split_student_blocks(lines):
    blocks = []
    current = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if re.fullmatch(r"[0-9]{6,10}", line):
            if current:
                blocks.append(current)
            current = [line]
        elif current:
            # Ignore all page headings before the first student number.
            current.append(line)
    if current:
        blocks.append(current)
    return blocks


def extract_name_score(text):
    results = []
    statuses = {"完了", "未回答", "回答中"}
    for block in split_student_blocks(normalize_lines(text)):
        # Require a name followed by the response status. This also excludes
        # page controls or unrelated numbers that happen to resemble an ID.
        if len(block) < 3 or block[2] not in statuses:
            continue
        name, status = block[1:3]
        unanswered = status == "未回答"
        score, full_score = 0, 100
        for line in block[3:]:
            match = re.fullmatch(r"([0-9]+)\s*/\s*([0-9]+)\s*点?", line)
            if match:
                score, full_score = map(int, match.groups())
                if full_score <= 0 or score > full_score:
                    raise ValueError("点数または満点が不正な行があります。入力データを確認してください。")
                break
            if line in statuses:
                break
        if unanswered:
            score = 0
        results.append({
            "名前": mask_name(name),
            "点数": score,
            "満点": full_score,
            "グラフ用点数": score / full_score * 100,
            "未回答": unanswered,
        })
    return results


def get_japanese_font():
    preferred_fonts = [
        "Noto Sans CJK JP",
        "Noto Sans JP",
        "IPAexGothic",
        "IPAGothic",
        "Hiragino Sans",
        "Yu Gothic",
        "Meiryo"
    ]

    available_fonts = {
        f.name: f.fname for f in fm.fontManager.ttflist
    }

    for font_name in preferred_fonts:
        if font_name in available_fonts:
            return font_name

    return None


def make_graph(df, test_name):
    font_name = get_japanese_font()

    if font_name:
        plt.rcParams["font.family"] = font_name

    plt.rcParams["axes.unicode_minus"] = False

    answered_df = df[df["未回答"] == False]

    mean = answered_df["グラフ用点数"].mean() if not answered_df.empty else 0.0
    sd = answered_df["グラフ用点数"].std(ddof=0) if not answered_df.empty else 0.0

    names = df["名前"].tolist() + ["平均"]
    graph_scores = df["グラフ用点数"].tolist() + [mean]

    x = np.arange(len(names))

    fig, ax = plt.subplots(
        figsize=(max(10, len(names) * 0.45), 6)
    )

    colors = ["steelblue"] * len(df) + ["red"]

    bars = ax.bar(
        x,
        graph_scores,
        color=colors
    )

    for i, bar in enumerate(bars):
        height = bar.get_height()
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            height + 1,
            f"{height:.1f}",
            ha="center",
            va="bottom",
            fontsize=9
        )

    mean_index = len(names) - 1

    ax.errorbar(
        mean_index,
        mean,
        yerr=sd,
        fmt="none",
        ecolor="black",
        capsize=6,
        linewidth=1.5
    )

    ax.axhline(
        mean,
        color="black",
        linewidth=1.2,
        label=f"平均 {mean:.2f}"
    )

    ax.axhline(
        mean - sd,
        color="red",
        linewidth=1.0,
        label=f"平均−SD {mean - sd:.2f}"
    )

    ax.axhline(
        mean + sd,
        color="yellow",
        linewidth=1.0,
        label=f"平均＋SD {mean + sd:.2f}"
    )

    ax.text(
        0.02,
        0.95,
        f"平均 = {mean:.2f}\nSD = {sd:.2f}",
        transform=ax.transAxes,
        fontsize=12,
        va="top",
        bbox=dict(
            boxstyle="round",
            facecolor="white",
            alpha=0.8
        )
    )

    ax.set_title(test_name)
    # Keep the title in a separate top margin, above the 100-point labels.
    title = textwrap.fill(test_name, width=max(30, int(fig.get_figwidth() * 4)))
    fig.suptitle(title, y=0.98, fontsize=14).set_in_layout(False)
    ax.set_ylabel("点数（100点換算）")
    ax.set_xticks(x)
    ax.set_xticklabels(names, rotation=90)
    ax.set_ylim(0, 100)
    ax.legend()
    ax.legend(loc="upper right")
    ax.grid(axis="y", linestyle="--", alpha=0.3)

    fig.tight_layout()
    # Use only the figure title; clear any legacy title above the axes.
    for location in ("left", "center", "right"):
        ax.set_title("", loc=location)

    title_margin = 0.08 + 0.05 * title.count("\n")
    fig.tight_layout(rect=(0, 0, 1, 1 - title_margin))

    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=200)
    plt.close(fig)
    buffer.seek(0)

    return buffer, mean, sd


def make_output_text(results):
    # Keep the original header, masking, raw scores, BOM and line endings.
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["名前", "点数"])
    writer.writerows((row["名前"], row["点数"]) for row in results)
    return output.getvalue().encode("utf-8-sig")


def safe_filename(test_name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", test_name).strip().strip(".")
    return name[:100] or "name_score"


def make_export_name(text, fallback_name="name_score"):
    lines = normalize_lines(text)
    first_line = next((line.strip().rstrip("\\").strip()
                       for line in text.lstrip("\ufeff").splitlines()
                       if line.strip().rstrip("\\").strip()), "")
    first_line = re.sub(r"^#{1,6}\s+", "", first_line)
    # Older exports start directly with the student number or column headers.
    if not lines or re.fullmatch(r"[0-9]{6,10}", lines[0]) or lines[0] in {
        "生徒番号", "表示名", "回答状況", "点数"
    }:
        title = fallback_name.strip() or "name_score"
    else:
        title = first_line

    # Read actual score denominators; do not use the parser's default 100
    # for unanswered students, or page counters in the heading.
    counts = set()
    for block in split_student_blocks(lines):
        if len(block) < 3 or block[2] not in {"完了", "未回答", "回答中"}:
            continue
        for line in block[3:]:
            match = re.fullmatch(r"[0-9]+\s*/\s*([0-9]+)\s*点?", line)
            if match:
                counts.add(int(match.group(1)))
                break
            if line in {"完了", "未回答", "回答中"}:
                break
    if len(counts) > 1:
        raise ValueError("点数の分母が混在しているため問題数を決められません。1つのテストのデータを入力してください。")
    count = next(iter(counts), None)
    if count is not None:
        suffix = f"{count}問"
        if not title.endswith(suffix):
            title += suffix
    return safe_filename(title), count


def make_download_html(files, export_id):
    # Embed data as base64 and escape '<' in JSON so user input cannot end
    # the script element. Downloads happen in the browser, never on the server.
    payload = [{"name": name, "mime": mime,
                "data": base64.b64encode(data).decode("ascii")}
               for name, mime, data in files]
    payload_json = json.dumps(payload, ensure_ascii=True).replace("<", "\\u003c")
    id_json = json.dumps(export_id)
    return """<!doctype html><html><body><script>
const files = PAYLOAD;
const exportId = EXPORT_ID;
let alreadyStarted = false;
try {
    alreadyStarted = sessionStorage.getItem('monogusa-export') === exportId;
    sessionStorage.setItem('monogusa-export', exportId);
} catch (_) {}
if (!alreadyStarted) {
    files.forEach((file, index) => {
        setTimeout(() => {
            const bytes = Uint8Array.from(atob(file.data), c => c.charCodeAt(0));
            const url = URL.createObjectURL(new Blob([bytes], {type: file.mime}));
            const link = document.createElement('a');
            link.href = url;
            link.download = file.name;
            document.body.appendChild(link);
            link.click();
            link.remove();
            setTimeout(() => URL.revokeObjectURL(url), 60000);
        }, index * 700);
    });
}
</script></body></html>""".replace("EXPORT_ID", id_json).replace("PAYLOAD", payload_json)


def main():
    st.set_page_config(page_title="名前・正解数抽出", layout="centered")
    st.title("名前・正解数抽出アプリ")
    st.caption("データを入れて「確認」を押すと、TXTとPNGグラフを作成します。")
    st.info("Desktopに保存する場合は、ブラウザのダウンロード先をDesktopに設定してください。")
    st.caption("ファイルをドロップして「確認」を押すと、テスト名＋問題数でTXTとPNGを作成します。")

    with st.form("export_form"):
        test_name = st.text_input("テスト名を入力してください", value="name_score")
        uploaded_file = st.file_uploader(
            "txt または csv ファイルをドラッグ＆ドロップしてください", type=["txt", "csv"]
        )
        pasted_text = st.text_area("または、ここにデータを直接コピペしてください", height=300)
        st.caption("ファイルと貼り付けの両方がある場合は、ファイルを使用します。")
        submitted = st.form_submit_button("確認", type="primary")

    if submitted:
        st.session_state.pop("export_files", None)
        try:
            text = read_file(uploaded_file) if uploaded_file is not None else pasted_text
            if not text.strip():
                st.warning("ファイルをドロップするか、データを貼り付けてください。")
            text = read_file(uploaded_file) if uploaded_file is not None else ""
            if uploaded_file is None:
                st.warning("ファイルをドロップしてください。")
            elif not text.strip():
                st.warning("ファイルが空です。データを含むファイルをドロップしてください。")
            else:
                results = extract_name_score(text)
                if not results:
                    st.warning("生徒データが見つかりません。生徒番号・表示名・回答状況・点数を含めてください。")
                else:
                    name = safe_filename(test_name)
                    graph, _, _ = make_graph(pd.DataFrame(results), test_name.strip() or name)
                    upload_name = re.sub(r"\.(txt|csv)$", "", uploaded_file.name, flags=re.I)
                    name, question_count = make_export_name(text, upload_name)
                    if question_count is None:
                        st.warning("問題数を読み取れないため、ファイル名にはテスト名のみを使用します。")
                    graph, _, _ = make_graph(pd.DataFrame(results), name)
                    files = [
                        (f"{name}.txt", "text/plain", make_output_text(results)),
                        (f"{name}_グラフ.png", "image/png", graph.getvalue()),
                    ]
                    st.session_state["export_files"] = {"files": files, "count": len(results)}
                    html = make_download_html(files, uuid.uuid4().hex)
                    # Newer Streamlit releases replace components.html with st.iframe.
                    if hasattr(st, "iframe"):
                        st.iframe(html, height=1)
                    else:
                        components.html(html, height=1)
        except ValueError as exc:
            st.error(str(exc))

    output = st.session_state.get("export_files")
    st.caption("Desktopに保存する場合は、ブラウザのダウンロード先をDesktopに設定してください。")
    if output:
        st.success(f"{output['count']}名分のTXTとPNGを作成しました。")
        st.caption("自動で保存されない場合は、下のボタンから保存してください。")
        for label, (filename, mime, data) in zip(
            ["TXTを保存", "PNGグラフを保存"], output["files"]
        ):
            st.download_button(label, data=data, file_name=filename, mime=mime)


if __name__ == "__main__":
    main()
