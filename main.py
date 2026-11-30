import pandas as pd
from datetime import date
from pathlib import Path
from shutil import copyfile
from sys import argv, exit
from phonenumbers import parse, format_number, is_valid_number, PhoneNumberFormat
from numpy import nan
from docx import Document

if len(argv) < 4:
    print(
        f"Usage: python {argv[0]} <デジコアDB CSV> <部員名簿テンプレート xlsx> <役員変更届 docx>"
    )
    exit(1)

df = pd.read_csv(
    argv[1],
    encoding="utf-8",
    dtype={"phone_number": str, "parent_cellphone_number": str},
)

# 全ての空欄について、NaNとして扱う。
df = df.replace("", nan)

# 念の為カラムを絞る

df = df[
    [
        "student_number",
        "is_male",
        "first_name",
        "last_name",
        "school_grade",
        "phone_number",
        "parent_name",
        "parent_first_name",
        "parent_last_name",
        "parent_cellphone_number",
    ]
]

# 学籍番号を大文字にする
df["student_number"] = df["student_number"].str.upper()


# ユーザ本人について、(デジコア側の事情で)氏名が逆に入っているので、修正する
df[["first_name", "last_name"]] = df[["last_name", "first_name"]]


# is_maleをgenderに写し、is_maleカラムを捨てる
df["gender"] = df["is_male"].map({1: "男", 0: "女"})
df = df.drop(columns=["is_male"])

# 学年の表記を指定された形式にする
df["school_grade"] = df["school_grade"].map(
    {
        1: "1年",
        2: "2年",
        3: "3年",
        4: "4年",
        5: "修1",
        6: "修2",
        7: "博1",
        8: "博2",
        9: "博3",
    }
)

# 電話番号にハイフンを入れる


def format_phone(val):
    # NaNにはNaNを
    if pd.isna(val):
        return nan
    # 電話番号(ハイフンなし)をパースする。 "JP"を指定しているのは、国内電話番号周りのため
    parsed = parse(val, "JP")

    def format(parsed):
        # 日本国内の電話番号だった場合、国内電話の番号として出力
        if parsed.country_code == 81:
            return format_number(parsed, PhoneNumberFormat.NATIONAL)
        # そうでなかった場合、国際電話の番号として出力
        else:
            return format_number(parsed, PhoneNumberFormat.INTERNATIONAL)

    if is_valid_number(parsed):
        return format(parsed)
    else:
        # とりあえず、先頭に"プラス"を付けることで、国際電話(国コード付き電話番号)として有効な番号にならないか試行する。
        parsed = parse("+" + val, "JP")
        if is_valid_number(parsed):
            return format(parsed)
        else:
            # だめだったら、元の番号を表示、CSVにはエラー表示付きで出力させておく
            # やっぱNaNにする
            print(f"Parse Error! Phone Number: {val}")
            return nan


# 変換適用前のデータフレームを保持する
old_df = df.copy()

phone_numbers = ["phone_number", "parent_cellphone_number"]
df[phone_numbers] = df[phone_numbers].map(format_phone)


# パースできなかった or NaNであった レコードの学籍番号一覧を取得
student_numbers = df[df[phone_numbers].isna().any(axis=1)]["student_number"]
# 旧DFからレコードを持ってきて、だめだったやつを表示
print("\n\n-----failed to parse phone number-----\n")
print(old_df[old_df["student_number"].isin(student_numbers)])

# だめだったやつを捨てる
df = df.dropna(subset=phone_numbers)

# 保護者氏名の分離
# parent_nameに名前が存在し、parent_{last,first}_nameが空、
# 全てについて非NaN、parent_nameのみNaN という3種類の"正常"な状態が存在する。
# 部員名簿上、保護者の氏名の間に空白を入れる必要があるため、氏名を分離した状態で格納したい。
# 保護者と本人の名字は大体のケースにおいて一致するため、本人の氏をベースとして判定する。
# これだけではコケるケースもあるため、フォールバック的な処理も行う。


def split_parent_name(row):
    p_name = row["parent_name"]
    p_first = row["parent_first_name"]
    p_last = row["parent_last_name"]
    s_last = row["last_name"]

    if pd.notna(p_first) and pd.notna(p_last):
        return p_last, p_first

    if pd.isna(p_name):
        return p_last, p_first

    # 1. 空白での分割を試みる
    parts = str(p_name).strip().split()
    if len(parts) >= 2:
        return parts[0], " ".join(parts[1:])

    # 2. 本人の名字で始まるかチェック
    if pd.notna(s_last):
        s_last_str = str(s_last).strip()
        p_name_str = str(p_name).strip()
        if p_name_str.startswith(s_last_str):
            first = p_name_str[len(s_last_str) :].strip()
            if first:
                return s_last_str, first

    # 3. 分割できない場合は、保護者氏名を空(NaN)にする
    return nan, nan


old_df = df.copy()

# 実行
name_columns = ["parent_last_name", "parent_first_name"]
df[name_columns] = df.apply(lambda row: pd.Series(split_parent_name(row)), axis=1)

# パースに失敗していそうなレコードの学籍番号を取得
student_numbers = df[df[name_columns].isna().any(axis=1)]["student_number"]

# 旧DFからレコードを持ってきて、だめだったやつを表示
print("\n\n-----failed to parse parent name-----\n")
print(old_df[old_df["student_number"].isin(student_numbers)])

# parent_nameを削除
df = df.drop(columns=["parent_name"])

# 本人、保護者それぞれの氏名を、全角スペースを挟んで結合
df["name"] = df["last_name"] + "　" + df["first_name"]
df["parent_name"] = df["parent_last_name"] + "　" + df["parent_first_name"]

# 不要になったカラムを捨てる
df = df.drop(
    columns=["last_name", "first_name", "parent_last_name", "parent_first_name"]
)

# 役職周りを設定する

# docxからテーブルを読み込む
doc = Document(argv[3])
res = []
for table in doc.tables:
    for row in table.rows:
        res.append([cell.text.strip() for cell in row.cells])
    if res[0][0] == "No":
        break
    else:
        res.clear()
# データフレームにする
stuffs = pd.DataFrame(res)
stuffs.columns = stuffs.iloc[0].str.replace(r"\s+", "", regex=True)
stuffs = stuffs[1:].reset_index(drop=True)

# 役職名と学籍番号のみを抽出、カラムの名前を良い感じに
stuffs = stuffs[["役職名", "学籍番号"]].rename(
    columns={"役職名": "position", "学籍番号": "student_number"}
)
# dfに合わせ、stuffsの学籍番号も大文字にする
stuffs["student_number"] = stuffs["student_number"].str.upper()

print("\n\n-----役員-----")
print(stuffs)

# docxの並び順(=役職順)をソートキーにする
stuffs["position_order"] = pd.factorize(stuffs["position"])[0]

# stuffsとdfを結合する
df = df.merge(stuffs, on="student_number", how="left")

# 役職順に並べ、役員を上に持ってくる
df = df.sort_values("position_order", na_position="last", kind="stable").drop(
    columns="position_order"
)

# done!
print("\n\n")
print(df)

# テンプレートを破壊するのをやめる
out_dir = Path("out")
out_dir.mkdir(exist_ok=True)
output = out_dir / f"部員名簿{date.today():%Y-%m-%d}.xlsx"
copyfile(argv[2], output)

with pd.ExcelWriter(
    output, engine="openpyxl", mode="a", if_sheet_exists="overlay"
) as writer:
    df[
        [
            "position",
            "student_number",
            "school_grade",
            "gender",
            "name",
            "phone_number",
            "parent_name",
            "parent_cellphone_number",
        ]
    ].to_excel(
        writer,
        sheet_name="部員名簿",
        startrow=7,
        startcol=1,
        index=False,
        header=False,
    )

    # 団体名を記入
    writer.sheets["部員名簿"]["B4"] = "デジクリ"
