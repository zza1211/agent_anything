"""Bounded, read-only local evidence collection. No model or network client."""
from collections import Counter
import fnmatch
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

from .documents import EXTENSIONS
from .state import require

MAX_ITEMS = 25000
MAX_FILES = 1200
MAX_BYTES = 128 * 1024 * 1024
MAX_FILE = 8 * 1024 * 1024
MAX_TEXT = 12 * 1024 * 1024
SKIP = {'node_modules','__pycache__','dist','vendor','target','build','venv','cache','coverage',
        'out','appdata','programdata','windows','system volume information','logs','packages-lock',
        'package-lock.json','yarn.lock','pnpm-lock.yaml','poetry.lock','uv.lock','ntuser.dat',
        'memory','instance','oc','thumbs.db','id_rsa','id_ed25519','secrets','credentials','private'}
PRIVATE = re.compile(r'(?i)(?:^|[._\- ])(?:env|tokens?|passwords?|passwds?|credentials?|secrets?|auth|private|keys?|cookies?|apikey|api_key)(?:[._\- ]|$)|密钥|密码|口令|私钥|仅本机|机密')
SECRET = re.compile(r'(?i)-----BEGIN [A-Z ]*PRIVATE KEY|(?:sk-|gh[pousr]_|github_pat_|AKIA|xox[baprs]-)[A-Za-z0-9_\-]{10,}|'
                    r'bearer\s+\S{6,}|(?:api[_-]?key|access[_-]?token|secret|passwd|password|密码|私钥|密钥|authorization|token)[\s"\x27]*[:=]\s*\S+|'
                    r'https?://[^/\s]{1,100}:[^/\s]{1,100}@')
ANCHOR = re.compile(r'(?i)^readme\b|项目说明|目标|工作计划|研究计划|路线图|roadmap|changelog|周报|进展|复盘|设计方案')
PROSE = {'.md','.mdx','.rst','.txt','.pdf','.docx','.pptx','.org','.adoc','.xlsx','.csv'}


def unsafe(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info,'st_file_attributes',0) & 0x400)


def identity(path):
    info = path.lstat()
    require(not unsafe(info) and stat.S_ISDIR(info.st_mode),'目录已移动或是链接，请重新选择')
    return f'{info.st_dev}:{info.st_ino}'


def validate_root(raw, runtime):
    require(isinstance(raw,str) and 1<=len(raw)<=1024 and not raw.replace('\\','/').startswith('//'),
            '请选择本机的绝对目录，不支持网络共享')
    path = Path(raw)
    require(path.is_absolute() and '..' not in path.parts and path.parent!=path,'请指定具体项目文件夹，不能使用磁盘根目录')
    if os.name=='nt':
        import ctypes
        require(ctypes.windll.kernel32.GetDriveTypeW(path.anchor) in (2,3,6),'请使用本地磁盘')
    for parent in (path,*path.parents):
        require(not unsafe(parent.lstat()),'不能使用软链接或目录联接')
    root = path.resolve(strict=True)
    personal = Path.home().resolve()
    require(root!=personal and not personal.is_relative_to(root),'请指定工作项目，不能选择整个用户目录')
    require(root.name.lower() not in SKIP and not any(p.startswith('.') or PRIVATE.search(p)
                    for p in root.parts[1:]),'请选择普通项目目录，不能选择隐藏、私密或系统目录')
    protected = (Path(runtime).resolve(),Path(__file__).resolve().parent)
    for d in protected:
        require(not root.is_relative_to(d) and not d.is_relative_to(root),'不能选择主脑运行目录或其上级目录')
    identity(root)
    return root


def inventory(root, days, excludes):
    counts = Counter()
    found = []
    visited = 0
    recent = time.time()-days*86400
    stack = [root]
    while stack and visited<MAX_ITEMS:
        folder = stack.pop()
        try:
            if unsafe(folder.lstat()) or not folder.resolve().is_relative_to(root):
                counts['链接或特殊文件'] += 1
                continue
            with os.scandir(folder) as entries:
                for entry in entries:
                    visited += 1
                    if visited>MAX_ITEMS:
                        break
                    name = entry.name.lower()
                    path = Path(entry.path)
                    rel = path.relative_to(root).as_posix()
                    if (name in SKIP or name.startswith(('.','~','$')) or PRIVATE.search(name)
                            or name.endswith(('.min.js','.min.css','.map','.lock','.log','.jsonl','.ndjson'))):
                        counts['隐藏、依赖或敏感名称'] += 1
                        continue
                    if any(fnmatch.fnmatchcase(rel.lower(),p) or fnmatch.fnmatchcase(name,p)
                           or rel.lower().startswith(p.rstrip('/')+'/') for p in excludes):
                        counts['自定义排除'] += 1
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        counts['无法访问'] += 1
                        continue
                    if getattr(info,'st_file_attributes',0) & 0x6:
                        counts['隐藏或系统文件'] += 1
                    elif unsafe(info):
                        counts['链接或特殊文件'] += 1
                    elif stat.S_ISDIR(info.st_mode):
                        if len(path.relative_to(root).parts)<18:
                            stack.append(path)
                        else:
                            counts['目录深度限制'] += 1
                    elif not stat.S_ISREG(info.st_mode) or info.st_nlink>1:
                        counts['链接或特殊文件'] += 1
                    elif path.suffix.lower() not in EXTENSIONS:
                        counts['格式未支持'] += 1
                    elif info.st_size>MAX_FILE or not info.st_size:
                        counts['空文件或超过 8 MiB'] += 1
                    elif info.st_mtime<recent and not ANCHOR.search(name):
                        counts['时间范围外'] += 1
                    else:
                        rank = 0 if ANCHOR.search(name) else 1 if path.suffix.lower() in PROSE else 2
                        found.append((rank,-info.st_mtime,rel,info.st_size))
        except OSError:
            counts['无法访问'] += 1
    if visited>=MAX_ITEMS:
        counts['已达遍历上限，范围不完整'] += 1
    found.sort()
    selection, size = [], 0
    for rank,negative,path,n in found:
        if len(selection)>=MAX_FILES or size+n>MAX_BYTES:
            counts['超出索引预算'] += 1
            continue
        size += n
        selection.append((path,-negative,n))
    return selection, counts


def read(root, relative):
    path = root/relative
    require(not Path(relative).is_absolute() and '..' not in Path(relative).parts,'路径越界')
    for p in (path,*path.parents):
        require(not unsafe(p.lstat()),'链接或特殊文件')
        if p==root:
            break
    require(path.resolve(strict=True).is_relative_to(root),'路径越界')
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and before.st_nlink==1 and before.st_size<=MAX_FILE,'文件类型或大小变化')
    with path.open('rb') as f:
        info = os.fstat(f.fileno())
        require(os.path.samestat(before,info),'文件已变化')
        data = f.read(MAX_FILE+1)
        end = os.fstat(f.fileno())
        require(len(data)<=MAX_FILE and len(data)==end.st_size and info.st_mtime_ns==end.st_mtime_ns,
                '读取时文件变化')
    return hashlib.sha256(data).hexdigest(),data


def extract_safe(relative, raw):
    from .documents import extract
    if Path(relative).suffix.lower() in ('.pdf','.docx','.pptx','.xlsx'):
        # Expensive parsers run with a deadline and no inherited model credentials.
        import json
        env = {k:v for k,v in os.environ.items() if k.upper() in
               ('SYSTEMROOT','WINDIR','PATH','TEMP','TMP','TMPDIR','LANG')}
        try:
            result = subprocess.run([sys.executable,'-I','-B','-c',
                "import sys,json;sys.path.insert(0,sys.argv[1]);from director.documents import extract\n"
                "try: print(json.dumps(extract(sys.argv[2],sys.stdin.buffer.read())))\n"
                "except ValueError as e: print(json.dumps(str(e)))",
                str(Path(__file__).resolve().parents[1]), 'doc'+Path(relative).suffix.lower()],
                env=env,timeout=12,input=raw,capture_output=True,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            chunks = json.loads(result.stdout)
        except (OSError,subprocess.TimeoutExpired,ValueError):
            raise ValueError('文档解析失败或超时') from None
        if isinstance(chunks,str):
            raise ValueError(chunks[:90])
    else:
        chunks = extract(relative,raw)
    require(chunks,'没有可提取内容')
    require(not SECRET.search(''.join(t for _,t in chunks)) and
            not SECRET.search('\n'.join(t for _,t in chunks)),'疑似敏感内容，整份跳过')
    return chunks
