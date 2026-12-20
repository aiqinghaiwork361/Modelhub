#!/usr/bin/env python3
# MiniKB —— 本地迷你知识库储存器：纯 stdlib，单文件，可公开分发。
# 面向个人产品发布场景：方案、日志、决策随手存，离线可查，Markdown 可导出。
# 版本：1.0.0
# 存储：kb\entries.jsonl（一行一条 JSON），每次写入前滚动备份最近 5 份到 kb\backup\。
# 用法：
#   py -3 kb.py init [目录]                        # 在新目录初始化知识库（建 kb\ 与 README）
#   py -3 kb.py add "标题" -c 方案 -t 安全,发布 --src 来源 - <<< 正文
#   py -3 kb.py add "标题" -c 日志 --file 正文.md
#   py -3 kb.py search 关键词 [-c 分类] [-t 标签] [-n 20]
#   py -3 kb.py list [-c 分类] [-n 30]
#   py -3 kb.py show <id>
#   py -3 kb.py tags
#   py -3 kb.py del <id>
#   py -3 kb.py export [输出.md]        # 全量导出为 Markdown（按分类分组）
import argparse, io, json, os, re, shutil, sys, time, uuid

VERSION = "1.0.0"
USAGE = """MiniKB —— 本地迷你知识库（零依赖单文件）
用法：
  kb.py init [目录]                        在新目录初始化知识库
  kb.py add "标题" -c 分类 -t 标签 --file 正文.md   （或 stdin 喂正文）
  kb.py search 关键词 [-c 分类] [-t 标签] [-n 20]
  kb.py list [-c 分类] [-n 30]
  kb.py show <id>
  kb.py tags
  kb.py del <id>
  kb.py export [输出.md]
  kb.py version
数据：MINIKB_HOME 或脚本目录下 kb\\entries.jsonl；写入前滚动备份 5 份。"""
BASE = os.environ.get("MINIKB_HOME") or os.path.dirname(os.path.abspath(__file__))
KB_DIR = os.path.join(BASE, "kb")
DATA_FILE = os.path.join(KB_DIR, "entries.jsonl")
BACKUP_DIR = os.path.join(KB_DIR, "backup")
MAX_BACKUPS = 5

def ensure_dir():
    os.makedirs(KB_DIR, exist_ok=True)
    os.makedirs(BACKUP_DIR, exist_ok=True)

def backup():
    if not os.path.isfile(DATA_FILE):
        return
    ensure_dir()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dst = os.path.join(BACKUP_DIR, "entries-%s.jsonl" % stamp)
    shutil.copy2(DATA_FILE, dst)
    olds = sorted(f for f in os.listdir(BACKUP_DIR) if f.startswith("entries-"))
    for old in olds[:-MAX_BACKUPS]:
        try:
            os.remove(os.path.join(BACKUP_DIR, old))
        except OSError:
            pass

def load_entries():
    """返回 (entries, skipped)。坏行跳过但计数，供上层提示，不静默。"""
    entries = []
    skipped = 0
    if not os.path.isfile(DATA_FILE):
        return entries, skipped
    with io.open(DATA_FILE, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                skipped += 1
    return entries, skipped

def read_body(args):
    if args.file:
        with io.open(args.file, encoding="utf-8-sig") as f:
            return f.read().strip()
    if not sys.stdin.isatty():
        return sys.stdin.read().strip()
    return ""

def cmd_init(argv):
    target = argv[0] if argv else os.getcwd()
    kb_path = os.path.join(target, "kb")
    os.makedirs(os.path.join(kb_path, "backup"), exist_ok=True)
    data_path = os.path.join(kb_path, "entries.jsonl")
    if not os.path.isfile(data_path):
        with io.open(data_path, "a", encoding="utf-8", newline="\n"):
            pass
    readme = os.path.join(target, "README.md")
    if not os.path.isfile(readme):
        with io.open(readme, "w", encoding="utf-8", newline="\n") as f:
            f.write("# %s\n\n由 MiniKB 初始化的知识库项目。\n" % os.path.basename(os.path.abspath(target)))
    print("知识库已初始化: %s" % kb_path)
    print("提示: 设环境变量 MINIKB_HOME=%s 可在任意目录使用本工具。" % target)
    return 0

def cmd_add(argv):
    if not argv:
        print('用法: kb.py add "标题" -c 分类 -t 标签1,标签2 [--src 来源] [--file 正文文件] [正文从stdin]')
        return 1
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("title")
    parser.add_argument("-c", "--category", default="杂记")
    parser.add_argument("-t", "--tags", default="")
    parser.add_argument("--src", default="")
    parser.add_argument("--file", default="")
    args = parser.parse_args(argv)

    body = read_body(args)
    if not body:
        print("正文为空（用 --file 指定文件，或从 stdin 喂入）")
        return 1

    backup()
    ensure_dir()
    entry = {
        "id": time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6],
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "category": args.category,
        "tags": [t.strip() for t in args.tags.split(",") if t.strip()],
        "title": args.title,
        "source": args.src,
        "body": body,
    }
    with io.open(DATA_FILE, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print("已存 %s  [%s] %s" % (entry["id"], entry["category"], entry["title"]))
    return 0

def score(entry, keywords, category, tags):
    total = 0
    title = entry.get("title", "")
    body = entry.get("body", "")
    etags = entry.get("tags", [])
    if category and entry.get("category") != category:
        return 0
    if tags and not any(t in etags for t in tags):
        return 0
    if not keywords and (category or tags):
        return 1  # 仅按分类/标签过滤时，通过过滤即命中
    for kw in keywords:
        if kw in title:
            total += 10
        if any(kw in t for t in etags):
            total += 5
        total += body.count(kw)
    return total

def split_keywords(query):
    return [w for w in re.split(r"[\s,，、]+", query.strip()) if w]

def cmd_search(argv):
    if not argv:
        print('用法: kb.py search "关键词" [-c 分类] [-t 标签] [-n 条数]')
        return 1
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("query")
    parser.add_argument("-c", "--category", default="")
    parser.add_argument("-t", "--tags", default="")
    parser.add_argument("-n", "--num", type=int, default=20)
    args = parser.parse_args(argv)

    keywords = split_keywords(args.query)
    tags = [t.strip() for t in args.tags.split(",") if t.strip()]
    entries, skipped = load_entries()
    hits = []
    for entry in entries:
        s = score(entry, keywords, args.category, tags)
        if s > 0:
            hits.append((s, entry))
    hits.sort(key=lambda x: (-x[0], x[1]["ts"]))
    if skipped:
        print("（跳过 %d 条损坏行）" % skipped)
    if not hits:
        print("无命中")
        return 0
    print("命中 %d 条（按相关度）:" % len(hits))
    for s, entry in hits[:args.num]:
        print("  [%s] %s  %s  <%s>" % (entry["id"], entry["ts"], entry["title"], ",".join(entry.get("tags", [])) or "-"))
    return 0

def cmd_list(argv):
    import argparse
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-c", "--category", default="")
    parser.add_argument("-n", "--num", type=int, default=30)
    args = parser.parse_args(argv)
    entries, skipped = load_entries()
    if args.category:
        entries = [e for e in entries if e.get("category") == args.category]
    entries.sort(key=lambda e: e["ts"], reverse=True)
    print("共 %d 条:" % len(entries))
    for entry in entries[:args.num]:
        print("  [%s] %s  [%s] %s" % (entry["id"], entry["ts"], entry.get("category", "-"), entry["title"]))
    if skipped:
        print("（另有 %d 条损坏行被跳过）" % skipped)
    return 0

def cmd_show(argv):
    if not argv:
        print("用法: kb.py show <id>")
        return 1
    target = argv[0]
    entries, _skipped = load_entries()
    for entry in entries:
        if entry["id"] == target or entry["id"].endswith(target):
            print("[%s] %s  [%s]  标签: %s  来源: %s" %
                  (entry["id"], entry["ts"], entry.get("category", "-"),
                   ",".join(entry.get("tags", [])) or "-", entry.get("source", "-")))
            print("标题: %s" % entry["title"])
            print("-" * 60)
            print(entry["body"])
            return 0
    print("未找到 id 以 %s 开头的条目" % target)
    return 1

def cmd_tags(argv):
    counter = {}
    entries, _skipped = load_entries()
    for entry in entries:
        for tag in entry.get("tags", []):
            counter[tag] = counter.get(tag, 0) + 1
    if not counter:
        print("暂无标签")
        return 0
    print("标签统计:")
    for tag, count in sorted(counter.items(), key=lambda x: -x[1]):
        print("  %-16s %d" % (tag, count))
    return 0

def cmd_export(argv):
    out_path = argv[0] if argv else os.path.join(KB_DIR, "export.md")
    entries, skipped = load_entries()
    entries.sort(key=lambda e: (e.get("category", ""), e["ts"]))
    lines = ["# ModelHub 知识库导出", "", "生成时间: %s    共 %d 条" % (time.strftime("%Y-%m-%d %H:%M:%S"), len(entries)), ""]
    current_cat = None
    for entry in entries:
        cat = entry.get("category", "杂记")
        if cat != current_cat:
            lines += ["", "## %s" % cat, ""]
            current_cat = cat
        lines.append("### [%s] %s" % (entry["id"], entry["title"]))
        lines.append("*%s  标签: %s  来源: %s*" % (entry["ts"], ",".join(entry.get("tags", [])) or "-", entry.get("source", "-")))
        lines += ["", entry["body"], ""]
    with io.open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    msg = "已导出 %d 条 -> %s" % (len(entries), out_path)
    if skipped:
        msg += "（跳过 %d 条损坏行）" % skipped
    print(msg)
    return 0

def cmd_del(argv):
    if not argv:
        print("用法: kb.py del <id>")
        return 1
    target = argv[0]
    entries, skipped = load_entries()
    keep = [e for e in entries if not (e["id"] == target or e["id"].endswith(target))]
    if len(keep) == len(entries):
        print("未找到 id 以 %s 开头的条目" % target)
        return 1
    backup()
    tmp = DATA_FILE + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for entry in keep:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    os.replace(tmp, DATA_FILE)
    msg = "已删除 %s，剩余 %d 条" % (target, len(keep))
    if skipped:
        msg += "（%d 条损坏行已随重写丢弃）" % skipped
    print(msg)
    return 0

def cmd_version(argv):
    print("MiniKB %s" % VERSION)
    return 0

def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    if len(sys.argv) < 2:
        print(USAGE)
        return 1
    cmd, rest = sys.argv[1], sys.argv[2:]
    handlers = {"add": cmd_add, "search": cmd_search, "list": cmd_list,
                "show": cmd_show, "tags": cmd_tags, "export": cmd_export,
                "del": cmd_del, "init": cmd_init, "version": cmd_version}
    handler = handlers.get(cmd)
    if not handler:
        print(USAGE)
        return 1
    return handler(rest)

if __name__ == "__main__":
    sys.exit(main())
