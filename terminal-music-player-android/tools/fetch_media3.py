"""media3 (ExoPlayer) 依赖闭包下载器 —— vendor 进 libs/ 的一次性工具。

无 Gradle 环境下的手工依赖解析：
  1. 从种子 GAV 出发递归解析 POM（跳过 test/provided scope 与 optional 依赖）
  2. 下载对应 .aar/.jar 到 libs/，文件名 = artifact-version.ext（同名去重）
  3. 输出闭包清单，供 build.bat 拆包使用

仓库顺序：Google Maven 优先（media3 只在 google()），Maven Central 兜底（guava）。
阿里云 google 镜像作为网络不通时的后备。

用法：python tools/fetch_media3.py
"""
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
LIBS = os.path.normpath(os.path.join(HERE, "..", "libs"))

REPOS = [
    "https://dl.google.com/dl/android/maven2",
    "https://repo1.maven.org/maven2",
    "https://maven.aliyun.com/repository/google",
    "https://maven.aliyun.com/repository/central",
]

# 本地播放最小种子：exoplayer 聚合模块会带出 common/container/extractor/decoder/datasource
SEEDS = [
    ("androidx.media3", "media3-exoplayer", "1.11.1"),
]

# 已知纯编译期依赖（注解、错误注入注解等），跳过不下载可减小包体；
# 但保留 androidx.annotation 的运行时 jar 无害且避免某些反射检查缺类——按需取舍。
SKIP_ARTIFACTS = {
    ("com.google.errorprone", "error_prone_annotations"),
    ("com.google.j2objc", "j2objc-annotations"),
    ("org.checkerframework", "checker-qual"),
    ("org.codehaus.mojo", "animal-sniffer-annotations"),
}

POM_NS = "{http://maven.apache.org/POM/4.0.0}"


def _url(repo, group, artifact, version, filename):
    gpath = group.replace(".", "/")
    return f"{repo}/{gpath}/{artifact}/{version}/{filename}"


def _fetch(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "fetch-media3/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _download_first(repo_list, group, artifact, version, filename, dest):
    for repo in repo_list:
        url = _url(repo, group, artifact, version, filename)
        try:
            data = _fetch(url)
        except Exception:
            continue
        with open(dest, "wb") as f:
            f.write(data)
        return url
    return None


def _parse_pom(data):
    """返回 [(group, artifact, version, scope, optional, type)] 直接依赖列表"""
    root = ET.fromstring(data)

    def text(parent, tag):
        el = parent.find(f"{POM_NS}{tag}")
        return el.text.strip() if el is not None and el.text else ""

    # 变量替换用的属性表（含 group/version 常见引用）
    props = {}
    props_el = root.find(f"{POM_NS}properties")
    if props_el is not None:
        for child in props_el:
            tag = child.tag.replace(POM_NS, "")
            props[tag] = (child.text or "").strip()
    group_id = text(root, "groupId")
    if not group_id:
        parent = root.find(f"{POM_NS}parent")
        group_id = text(parent, "groupId") if parent is not None else ""
    version = text(root, "version")
    if not version:
        parent = root.find(f"{POM_NS}parent")
        version = text(parent, "version") if parent is not None else ""
    props.setdefault("project.groupId", group_id)
    props.setdefault("project.version", version)
    props.setdefault("pom.groupId", group_id)
    props.setdefault("pom.version", version)

    def subst(v):
        if not v:
            return v
        def rep(m):
            return props.get(m.group(1), m.group(0))
        return re.sub(r"\$\{([^}]+)\}", rep, v)

    deps = []
    deps_el = root.find(f"{POM_NS}dependencies")
    if deps_el is None:
        return deps
    for dep in deps_el.findall(f"{POM_NS}dependency"):
        g = subst(text(dep, "groupId"))
        a = subst(text(dep, "artifactId"))
        v = subst(text(dep, "version"))
        scope = text(dep, "scope") or "compile"
        optional = text(dep, "optional") == "true"
        dtype = text(dep, "type") or "jar"
        deps.append((g, a, v, scope, optional, dtype))
    return deps


def resolve_closure(seeds):
    """BFS 解析传递闭包，返回 { (group, artifact): version }"""
    resolved = {}
    queue = list(seeds)
    seen = set()
    while queue:
        g, a, v = queue.pop(0)
        if (g, a) in seen:
            continue
        seen.add((g, a))
        if not v:
            print(f"!! 无法解析版本: {g}:{a}（parent BOM 变量），跳过", file=sys.stderr)
            continue
        pom_name = f"{a}-{v}.pom"
        tmp = os.path.join(LIBS, "_tmp.pom")
        os.makedirs(LIBS, exist_ok=True)
        url = _download_first(REPOS, g, a, v, pom_name, tmp)
        if url is None:
            print(f"!! POM 下载失败: {g}:{a}:{v}", file=sys.stderr)
            continue
        with open(tmp, "rb") as f:
            data = f.read()
        os.remove(tmp)
        if (g, a) in SKIP_ARTIFACTS:
            continue
        resolved[(g, a)] = v
        for dg, da, dv, scope, optional, dtype in _parse_pom(data):
            if scope in ("test", "provided") or optional:
                continue
            if dtype in ("aar", "jar", "bundle") and (dg, da) not in seen:
                queue.append((dg, da, dv))
    return resolved


def main():
    os.makedirs(LIBS, exist_ok=True)
    print(f"解析依赖闭包（种子 {len(SEEDS)} 个）…")
    closure = resolve_closure(SEEDS)
    print(f"闭包共 {len(closure)} 个构件：")
    for (g, a), v in sorted(closure.items()):
        print(f"  {g}:{a}:{v}")

    print("\n下载 AAR/JAR …")
    ok, fail = [], []
    for (g, a), v in sorted(closure.items()):
        # 优先 aar（androidx 库格式），失败回退 jar
        got = None
        for ext in ("aar", "jar"):
            dest = os.path.join(LIBS, f"{a}-{v}.{ext}")
            if os.path.exists(dest) and os.path.getsize(dest) > 0:
                got = dest
                break
            fname = f"{a}-{v}.{ext}"
            url = _download_first(REPOS, g, a, v, fname, dest)
            if url:
                got = dest
                print(f"  ✓ {a}-{v}.{ext}  ({os.path.getsize(dest)//1024} KB)")
                break
            if os.path.exists(dest):
                os.remove(dest)
        if got is None:
            fail.append(f"{g}:{a}:{v}")
        else:
            ok.append(got)
    if fail:
        print("\n!! 下载失败：")
        for f_ in fail:
            print(f"  {f_}")
        sys.exit(1)
    print(f"\n完成：{len(ok)} 个构件已 vendor 到 {LIBS}")


if __name__ == "__main__":
    main()
