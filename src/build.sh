#!/usr/bin/env bash
#!/bin/bash

set -e
# set -u

export DEBIAN_FRONTEND=noninteractive

# Usage:
#   error MESSAGE
error() {
    echo "::error::$*"
}

# Usage:
#   end_group
end_group() {
    echo "::endgroup::"
}

# Usage:
#   start_group GROUP_NAME
start_group() {
    echo "::group::$*"
}

env() {
    GITHUB_ENV=${GITHUB_ENV:-.env}
    param=$1
    value="${@:2}"
    grep -q "^$param=" $GITHUB_ENV &&
        sed -i "s|^$param=.*|$param=$value|" $GITHUB_ENV ||
        echo "$param=$value" >>$GITHUB_ENV
    export $param="$value"
    echo $param: $value
}
# SUDO=sudo
# command -v sudo &>/dev/null || SUDO=''
run_as_sudo() {
    _SUDO=sudo
    command -v sudo &>/dev/null || _SUDO=''
    echo "Running as sudo: $*"
    # PHẢI quote "$@". Không quote thì mỗi arg còn bị word-split: một sed
    # expression chứa dấu cách, ví dụ
    #   sed -i -e 's| buster/updates| buster/updates|g' file
    # bị tách thành nhiều arg và sed chết:
    #   sed: -e expression #5, char 2: unterminated `s' command
    # Đã gặp thật ở job archive-keyring buster, run 50275577359.
    if [[ $EUID -ne 0 ]]; then
        $_SUDO "$@"
    else
        "$@"
    fi
}
SUDO=${SUDO:-'run_as_sudo'}

start_group Dynamically set environment variable
# directory
env source_dir $(dirname $(realpath "$BASH_SOURCE"))
env source_var $(realpath $source_dir/var)
env source_lib $(realpath $source_dir/var/lib)
env debian_dir $(realpath $source_dir/debian)
env pwd_dir $(realpath $(dirname $source_dir))
env dists_dir $(realpath $pwd_dir/dists)
env ppa_dir $(realpath $pwd_dir/ppa)

# user evironment
env email ductn@diepxuan.com
env DEBEMAIL ductn@diepxuan.com
env EMAIL ductn@diepxuan.com
env DEBFULLNAME Tran Ngoc Duc
env NAME Tran Ngoc Duc
env GIT_COMMITTER_MESSAGE $GIT_COMMITTER_MESSAGE

# gpg key
env GPG_KEY_ID $GPG_KEY_ID
env GPG_KEY $GPG_KEY
env DEB_SIGN_KEYID $DEB_SIGN_KEYID

# debian
env changelog $(realpath $debian_dir/changelog)
env control $(realpath $debian_dir/control)
env controlin $(realpath $debian_dir/control.in)
env rules $(realpath $debian_dir/rules)
env timelog "$(Lang=C date -R)"

# plugin
env repository ${repository:-diepxuan/$MODULE}
env owner $(echo $repository | cut -d '/' -f1)
env project $(echo $repository | cut -d '/' -f2)
env module $(echo $project | sed 's/^php-//g')

# os evironment
[[ -f /etc/os-release ]] && . /etc/os-release
[[ -f /etc/lsb-release ]] && . /etc/lsb-release
CODENAME=${CODENAME:-$DISTRIB_CODENAME}
CODENAME=${CODENAME:-$VERSION_CODENAME}
CODENAME=${CODENAME:-$UBUNTU_CODENAME}

RELEASE=${RELEASE:-$(echo $DISTRIB_DESCRIPTION | awk '{print $2}')}
RELEASE=${RELEASE:-$(echo $VERSION | awk '{print $1}')}
RELEASE=${RELEASE:-$(echo $PRETTY_NAME | awk '{print $2}')}
RELEASE=${RELEASE:-${DISTRIB_RELEASE}}
RELEASE=${RELEASE:-${VERSION_ID}}
# RELEASE=$(echo "$RELEASE" | awk -F. '{print $1"."$2}')
RELEASE=$(echo "$RELEASE" | cut -d. -f1-2)
RELEASE=$(echo "$RELEASE" | tr '[:upper:]' '[:lower:]')
RELEASE=${RELEASE//[[:space:]]/}
RELEASE=${RELEASE%.}

DISTRIB=${DISTRIB:-$DISTRIB_ID}
DISTRIB=${DISTRIB:-$ID}
DISTRIB=$(echo "$DISTRIB" | tr '[:upper:]' '[:lower:]')

env CODENAME $CODENAME
env RELEASE $RELEASE
env DISTRIB $DISTRIB
end_group

cd $source_dir

start_group Fix apt sources
# SOURCES="/etc/apt/sources.list"
# BACKUP="${SOURCES}.bak"
APT_CONF="/etc/apt/apt.conf.d/99archive"

# Kiểm tra xem là Debian Buster
# if grep -q "buster" /etc/os-release; then
# Debian đã EOL: buster và bullseye. TRƯỚC ĐÂY chỉ có buster, nên bullseye
# vẫn trỏ deb.debian.org và chết ở bước cài dependency:
#   E: Failed to fetch http://deb.debian.org/debian-security/pool/updates/
#      main/g/gnupg2/gnupg_2.2.27-2+deb11u3_all.deb  404  Not Found
#   E: Unable to fetch some archives, maybe run apt-get update or try with
#      --fix-missing?
# (run 50279586477, job management on debian-11). deb.debian.org vẫn trả 200
# cho dists/bullseye/Release nên probe Release không phát hiện - đo 2026-12-14.
# Vì vậy hai codename EOL này chuyển thẳng sang archive.
#
# Tên suite security khác nhau: buster dùng buster/updates, bullseye dùng
# bullseye-security (đo 2026-12-18; hai tên còn lại đều 404). Giữ nhầm tên thì
# dòng security 404 và apt lại gãy.
if [[ "$CODENAME" == "buster" || "$CODENAME" == "bullseye" ]]; then
    TIMESTAMP=$(date +%Y%m%d-%H%M%S)
    mkdir -p /etc/apt/backup
    cp -a /etc/apt/sources.list /etc/apt/backup/sources.list.$TIMESTAMP 2>/dev/null || true
    cp -a /etc/apt/sources.list.d /etc/apt/backup/sources.list.d.$TIMESTAMP 2>/dev/null || true

    # Replace deb.debian.org -> archive.debian.org
    $SUDO sed -i \
        -e 's|http://deb.debian.org/debian|http://archive.debian.org/debian|g' \
        -e 's|http://deb.debian.org/debian-security|http://archive.debian.org/debian-security|g' \
        /etc/apt/sources.list

    # KHÔNG xoá dòng `buster/updates`: đó là suite SECURITY của buster trên
    # archive (buster-security không tồn tại, HTTP 404 — khác bullseye dùng
    # `bullseye-security`). Xoá nó thì apt chỉ còn `buster main` (libc6-dev
    # 2.28-10+deb10u1) trong khi image cài sẵn libc6 2.28-10+deb10u3, nên
    # `apt-get install build-essential` báo:
    #   build-essential : Depends: libc6-dev but it is not going to be installed
    #   E: Unable to correct problems, you have held broken packages.
    # Đã tái lập bằng podman debian:10: giữ dòng `buster/updates` thì cài
    # được, xoá thì đúng lỗi trên. buster-updates (không có security) vẫn bỏ.
    $SUDO sed -i '/buster-updates/d' /etc/apt/sources.list


    # Index của archive.debian.org được ký bằng key cũ của Debian; container
    # debian:10/11 không có key đó, nên apt báo NO_PUBKEY rồi install
    # chết với thông báo khó hiểu (build-essential : Depends: libc6-dev
    # but it is not going to be installed). Cần CẢ BA option; thiếu
    # AllowInsecureRepositories thì apt-get update báo "is not signed" và
    # danh sách package rỗng.
    printf '%s\n' \
        'Acquire::Check-Valid-Until "0";' \
        'Acquire::AllowInsecureRepositories "true";' \
        'APT::Get::AllowUnauthenticated "true";' |
        $SUDO tee "$APT_CONF" >/dev/null
fi

# --- Adjust for Ubuntu 24.10 ---
if [[ "$RELEASE" == "20.10" ]]; then
    sudo sed -i 's|archive.ubuntu.com/ubuntu|old-releases.ubuntu.com/ubuntu|g' /etc/apt/sources.list
    sudo sed -i 's|security.ubuntu.com/ubuntu|old-releases.ubuntu.com/ubuntu|g' /etc/apt/sources.list
    # sed -i 's/debhelper-compat (= 12)/debhelper-compat (= 11)/' debian/control || true
fi

# Ensure curl or wget exists
if command -v curl >/dev/null 2>&1; then
    FETCH="curl -fs -o /dev/null -w %{http_code}"
elif command -v wget >/dev/null 2>&1; then
    FETCH="wget --spider --server-response --quiet --output-document=-"
else
    echo "⚙️ Installing curl..."
    apt update || true
    apt install -y curl || true
    FETCH="curl -fs -o /dev/null -w %{http_code}"
fi
# Check repository availability
HTTP_CODE=$($FETCH "http://archive.ubuntu.com/ubuntu/dists/$CODENAME/Release" 2>/dev/null | tail -n1 | grep -oE '[0-9]{3}' | head -n1)

# Check if archive.ubuntu.com still accessible
# if ! curl -fsI "http://archive.ubuntu.com/ubuntu/dists/$CODENAME/Release" >/dev/null 2>&1; then
if [ "$HTTP_CODE" != "200" ]; then
    echo "⚠️ Repo $CODENAME không còn tồn tại trên archive.ubuntu.com"
    echo "➡️  Sẽ chuyển sang old-releases.ubuntu.com"

    # Backup sources.list và các file repo
    TIMESTAMP=$(date +%Y%m%d-%H%M%S)
    mkdir -p /etc/apt/backup
    cp -a /etc/apt/sources.list /etc/apt/backup/sources.list.$TIMESTAMP 2>/dev/null || true
    cp -a /etc/apt/sources.list.d /etc/apt/backup/sources.list.d.$TIMESTAMP 2>/dev/null || true

    # Xử lý định dạng cũ (.list)
    if grep -Rq "archive.ubuntu.com" /etc/apt/sources.list /etc/apt/sources.list.d 2>/dev/null; then
        echo "🛠  Cập nhật file .list cũ..."
        sed -i 's|http://archive.ubuntu.com/ubuntu|http://old-releases.ubuntu.com/ubuntu|g' /etc/apt/sources.list 2>/dev/null || true
        sed -i 's|http://security.ubuntu.com/ubuntu|http://old-releases.ubuntu.com/ubuntu|g' /etc/apt/sources.list 2>/dev/null || true
        sed -i 's|http://archive.ubuntu.com/ubuntu|http://old-releases.ubuntu.com/ubuntu|g' /etc/apt/sources.list.d/*.list 2>/dev/null || true
        sed -i 's|http://security.ubuntu.com/ubuntu|http://old-releases.ubuntu.com/ubuntu|g' /etc/apt/sources.list.d/*.list 2>/dev/null || true
    fi

    # Xử lý định dạng mới (.sources, deb822)
    if ls /etc/apt/sources.list.d/*.sources >/dev/null 2>&1; then
        echo "🛠  Cập nhật file .sources (deb822 format)..."
        for src in /etc/apt/sources.list.d/*.sources; do
            sed -i 's|http://archive.ubuntu.com/ubuntu|http://old-releases.ubuntu.com/ubuntu|g' "$src"
            sed -i 's|http://security.ubuntu.com/ubuntu|http://old-releases.ubuntu.com/ubuntu|g' "$src"
        done
    fi

    echo "✅ Repo sources đã được cập nhật."
else
    echo "✅ Repo $CODENAME vẫn còn hoạt động, không cần thay đổi."
fi

ls -lah /etc/apt/
ls -lah /etc/apt/sources.list.d/
cat /etc/apt/sources.list || true
cat /etc/apt/sources.list.d/ubuntu.sources || true
end_group


start_group Install Build Source Dependencies
APT_CONF_FILE=/etc/apt/apt.conf.d/50build-deb-action

cat | $SUDO tee "$APT_CONF_FILE" <<-EOF
APT::Get::Assume-Yes "yes";
APT::Install-Recommends "no";
Acquire::Languages "none";
quiet "yes";
EOF

# debconf has priority “required” and is indirectly depended on by some
# essential packages. It is reasonably safe to blindly assume it is installed.
printf "man-db man-db/auto-update boolean false\n" | $SUDO debconf-set-selections

$SUDO apt update || true
$SUDO apt-get install -y build-essential debhelper fakeroot gnupg reprepro wget curl git sudo vim locales lsb-release
$SUDO apt-get -y install lsb-release ca-certificates curl
$SUDO apt-get install -y python3 python3-pip python3-venv gcc python3-dev
$SUDO apt-get install -y debhelper dh-python python3-all python3-setuptools

# [[ ! -f /usr/share/keyrings/microsoft-prod.gpg ]] && {
#     [[ ! -f /etc/apt/trusted.gpg.d/microsoft.asc ]] && {
#         curl -fsSL https://packages.microsoft.com/keys/microsoft.asc |
#             $SUDO tee /etc/apt/trusted.gpg.d/microsoft.asc >/dev/null ||
#             echo "Failed to download Microsoft key to /etc/apt/trusted.gpg.d/microsoft.asc"
#     }

#     [[ -f /etc/apt/trusted.gpg.d/microsoft.asc ]] && {
#         cat /etc/apt/trusted.gpg.d/microsoft.asc |
#             $SUDO gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg ||
#             echo "Failed to dearmor key from /etc/apt/trusted.gpg.d/microsoft.asc"
#     } || {
#         curl -fsSL https://packages.microsoft.com/keys/microsoft.asc |
#             $SUDO gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg ||
#             echo "Failed to download and dearmor Microsoft key to /usr/share/keyrings/microsoft-prod.gpg"
#     }
# }

# [[ ! -f /etc/apt/sources.list.d/prod.list ]] &&
#     ! grep -q 'https://packages.microsoft.com' /etc/apt/sources.list /etc/apt/sources.list.d/* &&
#     echo https://packages.microsoft.com/config/$DISTRIB/$RELEASE/prod.list &&
#     curl -fsSL https://packages.microsoft.com/config/$DISTRIB/$RELEASE/prod.list |
#     $SUDO tee /etc/apt/sources.list.d/prod.list >/dev/null

# add repository for install missing depends
# if [[ $DISTRIB == "ubuntu" ]]; then
#     $SUDO apt install software-properties-common
#     $SUDO add-apt-repository ppa:ondrej/php -y
# elif [[ $DISTRIB == "debian" ]]; then
#     ${SUDO} curl -sSLo /tmp/debsuryorg-archive-keyring.deb https://packages.sury.org/debsuryorg-archive-keyring.deb
#     ${SUDO} dpkg -i /tmp/debsuryorg-archive-keyring.deb
#     echo "deb [signed-by=/usr/share/keyrings/deb.sury.org-php.gpg] https://packages.sury.org/php/ $CODENAME main" |
#         $SUDO tee /etc/apt/sources.list.d/php.list >/dev/null
# fi

$SUDO apt update || true
# In theory, explicitly installing dpkg-dev would not be necessary. `apt-get
# build-dep` will *always* install build-essential which depends on dpkg-dev.
# But let’s be explicit here.
# shellcheck disable=SC2086
$SUDO apt install -y debhelper-compat dpkg-dev libdpkg-perl dput tree devscripts
$SUDO apt install -y libdistro-info-perl
$SUDO apt install $INPUT_APT_OPTS -- $INPUT_EXTRA_BUILD_DEPS

# shellcheck disable=SC2086
$SUDO apt build-dep $INPUT_APT_OPTS -- "$source_dir" || true
$SUDO apt-get build-dep -y -- "$source_dir" || true
end_group

start_group "GPG/SSH Configuration"
if ! gpg --list-keys --with-colons | grep -q "fpr"; then
    echo "$GPG_KEY====" | tr -d '\n' | fold -w 4 | sed '$ d' | tr -d '\n' | fold -w 76 | base64 -di | gpg --batch --import || true
fi

#!/bin/bash

# Lấy danh sách tất cả GPG key IDs
KEYS=$(gpg --list-secret-keys --keyid-format=long | awk '/sec/{print $2}' | cut -d'/' -f2)

# Lặp qua từng key và chỉnh sửa
for KEY in $KEYS; do
    # `expire 0 / save` KHÔNG phải no-op: nó ký lại binding (uid self-sig
    # 0x13 + subkey binding 0x18) theo thời gian hiện tại. APT Debian 13
    # dùng sqv (Sequoia), đòi binding phải có hiệu lực TẠI thời điểm chữ ký
    # InRelease:
    #   Signing key on C8BD5D6C... is not bound:
    #     No binding signature at time 2026-12-14T03:19:15Z
    # Nên ký lại tại một mốc CỐ ĐỊNH = max(uid binding, created+1), để key
    # giữ nguyên binding qua mọi lần build. Sớm hơn uid binding thì gpg từ
    # chối (không backdate được); bằng đúng thời điểm tạo key thì gpg báo
    # `Time conflict`.
    target_ts=$(gpg --with-colons --list-secret-keys "$KEY" 2>/dev/null |
        awk -F: '
          $1 == "sec" || $1 == "ssb" { if ($6 + 1 > t) t = $6 + 1 }
          $1 == "uid" { if ($6 > t) t = $6 }
          END { print t }
        ')

    if [ -n "$target_ts" ]; then
        echo "Ký lại expire tại mốc ổn định: $target_ts"

        # Cập nhật expiration date của subkey
        gpg --batch --faked-system-time "${target_ts}!" --command-fd 0 --edit-key "$KEY" <<EOF || true
key 1
expire
0
save
EOF

        # Cập nhật expiration date của key chính
        gpg --batch --faked-system-time "${target_ts}!" --command-fd 0 --edit-key "$KEY" <<EOF || true
expire
0
save
EOF
    else
        echo "Không đọc được mốc ký lại của $KEY — bỏ qua expire."
    fi

    # Đặt key thành Ultimate Trust
    gpg --batch --command-fd 0 --edit-key "$KEY" <<EOF
trust
5
save
EOF
done

if gpg --list-secret-keys --keyid-format=long | grep -q "sec"; then
    export DEB_SIGN_KEYID=$(gpg --list-keys --with-colons --fingerprint | awk -F: '/fpr:/ {print $10; exit}')
fi
gpg --list-secret-keys --keyid-format=long
end_group

start_group View Source Code
echo $source_dir
ls -la $source_dir
echo $debian_dir
ls -la $debian_dir
end_group

# Update os release latest
# old_release_os=$(cat $changelog | head -n 1 | awk '{print $2}' | cut -d '+' -f2 | cut -d '~' -f1)
# sed -i -e "0,/$old_release_os/ s/$old_release_os/${DISTRIB}${RELEASE}/g" $changelog

# Update os codename
# old_codename_os=$(cat $changelog | head -n 1 | awk '{print $3}')
# sed -i -e "0,/$old_codename_os/ s/$old_codename_os/$CODENAME;/g" $changelog

# Update time building
# BUILDPACKAGE_EPOCH=${BUILDPACKAGE_EPOCH:-$(date -R)}
# sed -i -e "0,/<$email>  .*/ s/<$email>  .*/<$email>  $BUILDPACKAGE_EPOCH/g" $changelog

start_group Python detect annotations
# Python <=3.6 khác hẳn 3.7+ về annotation. KHÔNG chỉ đổi cú pháp — phải bỏ
# luôn `from __future__ import annotations`, vì PEP 563 chỉ tồn tại từ 3.7:
#   Syntax error in  utils/time.py
#   ('future feature annotations is not defined',)
#   Syntax error in  utils/libsysinfo/virt.py
#   ('from __future__ imports must occur at the beginning of the file', ...)
#   ImportError: cannot import name 'time'
#   (run 50330876798, management on ubuntu-18.04; buster 3.7 pass vì PEP 563
#    có ở đó).
#
# Và các thay thế ghi kiểu bằng `sed` rất dễ làm hỏng nội dung: biểu thức
# `([A-Za-z0-9_]+)\s*\|\s*([A-Za-z0-9_]+)` đổi cả chuỗi use-case trong
# docstring, ví dụ "status|enable|disable" -> "Union[status, enable]|disable".
# Vì vậy dùng python3 (có chắc chắn, build cần nó) để viết lại, chỉ chạm vào
# annotation thật.

PYTHON_VERSION=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
PYTHON_MAJOR=$(echo "$PYTHON_VERSION" | cut -d. -f1)
PYTHON_MINOR=$(echo "$PYTHON_VERSION" | cut -d. -f2)

echo "[INFO] Detected Python version: $PYTHON_MAJOR.$PYTHON_MINOR"

if [ "$PYTHON_MAJOR" -eq 3 ] && [ "$PYTHON_MINOR" -ge 7 ] && [ "$PYTHON_MINOR" -le 9 ]; then
    # Chuỗi future import
    FUTURE_LINE="from __future__ import annotations"

    # Thư mục project (chỉnh lại nếu cần)
    PROJECT_DIR="$source_dir"

    # Duyệt tất cả file .py
    find "$PROJECT_DIR" -type f -name "*.py" | while read -r file; do
        # Kiểm tra xem file đã có future import chưa (chỉ kiểm tra 5 dòng đầu)
        if head -n 10 "$file" | grep -qF "$FUTURE_LINE"; then
            continue
        fi

        # Thêm dòng future vào đầu file
        sed -i "1i $FUTURE_LINE" "$file"
        echo "Added future import to $file"
    done
elif [ "$PYTHON_MAJOR" -eq 3 ] && [ "$PYTHON_MINOR" -le 6 ]; then
    echo "⚠️ Python <= 3.6, cần sửa type hints và không dùng | trong type hint"
    python3 - "$source_dir" <<'PYEOF'
import io
import pathlib
import re
import sys
import tokenize

# Vì sao dùng tokenize chứ không sed: sed trên toàn văn bản đã chứng minh phá
# chuỗi use-case trong docstring:
#   "status|enable|disable" -> "Union[status, enable]|disable"
# Ở đây ta chia TỪNG DÒNG thành đoạn "sửa được" và đoạn STRING/COMMENT, chỉ
# áp regex lên đoạn sửa được, nên chuỗi không bao giờ bị chạm.
TYPE_ATOM = r"(?:[A-Za-z_][A-Za-z0-9_.]*)(?:\[[^\[\]]*\])?"
UNION = re.compile(TYPE_ATOM + r"(?:\s*\|\s*" + TYPE_ATOM + r")+")
GENERIC = [
    (re.compile(r"\blist\["), "List["),
    (re.compile(r"\bdict\["), "Dict["),
    (re.compile(r"\btuple\["), "Tuple["),
    (re.compile(r"\bset\["), "Set["),
    (re.compile(r"\bfrozenset\["), "FrozenSet["),
]
FUTURE = re.compile(r"^from __future__ import annotations[ \t]*\n", re.M)
TYPING_IMPORT = re.compile(r"^from typing import .*$", re.M)


def fix_union(m):
    parts = [p.strip() for p in m.group(0).split("|")]
    return "Union[" + ", ".join(parts) + "]"


def rewrite(src):
    # PEP 563 (from __future__ import annotations) CHỈ tồn tại từ Python 3.7.
    # Giữ nó ở 3.6 là SyntaxError:
    #   ('future feature annotations is not defined',)
    src = FUTURE.sub("", src)
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return src

    lines = src.splitlines(keepends=True)
    excluded = [[] for _ in range(len(lines) + 1)]
    for t in toks:
        if t.type not in (tokenize.STRING, tokenize.COMMENT):
            continue
        (sl, sc), (el, ec) = t.start, t.end
        if sl == el:
            excluded[sl].append((sc, ec))
        else:
            excluded[sl].append((sc, len(lines[sl - 1])))
            for ln in range(sl + 1, el):
                excluded[ln].append((0, len(lines[ln - 1])))
            excluded[el].append((0, ec))

    out = []
    for i, line in enumerate(lines, 1):
        spans = sorted(excluded[i])
        segs = []
        pos = 0
        for st, en in spans:
            if st > pos:
                segs.append((True, line[pos:st]))
            segs.append((False, line[st:en]))
            pos = max(pos, en)
        if pos < len(line):
            segs.append((True, line[pos:]))
        buf = []
        changed = False
        for editable, text in segs:
            if not editable:
                buf.append(text)
                continue
            new_text = UNION.sub(fix_union, text)
            for pat, rep in GENERIC:
                new_text = pat.sub(rep, new_text)
            new_text = new_text.replace(
                "from collections.abc import Iterator", "from typing import Iterator")
            if new_text != text:
                changed = True
            buf.append(new_text)
        out.append("".join(buf) if changed else line)
    src = "".join(out)

    need = [n for n in ("List", "Dict", "Tuple", "Set", "FrozenSet", "Union")
            if re.search(r"\b" + n + r"\[", src)]
    if need:
        imp = "from typing import " + ", ".join(need)
        m = TYPING_IMPORT.search(src)
        if m:
            existing = re.sub(r"^from typing import\s*", "", m.group(0))
            names = [x.strip() for x in existing.split(",") if x.strip()]
            for n in need:
                if n not in names:
                    names.append(n)
            src = src[:m.start()] + "from typing import " + ", ".join(names) + src[m.end():]
        else:
            # Chèn SAU shebang để không đẩy `from __future__` khỏi vị trí đầu
            # (lỗi 'from __future__ imports must occur at the beginning of the
            # file' đã gặp ở utils/libsysinfo/virt.py).
            ls = src.splitlines(keepends=True)
            idx = 1 if ls and ls[0].startswith("#!") else 0
            while idx < len(ls) and not ls[idx].strip():
                idx += 1
            ls.insert(idx, imp + "\n")
            src = "".join(ls)
    return src


root = pathlib.Path(sys.argv[1])
changed = 0
for f in root.rglob("*.py"):
    try:
        original = f.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        continue
    new = rewrite(original)
    if new != original:
        f.write_text(new, encoding="utf-8")
        changed += 1
print("rewrote %d files for Python <=3.6" % changed)
PYEOF

    echo "✅ Type hints fixed"
fi
end_group

start_group Update Package Configuration in Changelog
# Determine release_tag and package_clog from GitHub events or fallback to changelog

# Helper function to check if string is empty or only contains whitespace
is_empty_or_whitespace() {
    local str="$1"
    [[ -z "${str// }" ]] && [[ -z "${str//\t}" ]] && [[ -z "${str//\n}" ]] && return 0
    return 1
}

CHANGELOG_VERSION=$(head -n 1 "$changelog" | awk '{print $2}' | sed 's|[()]||g')
CHANGELOG_BASE_VERSION=${CHANGELOG_VERSION%%+*}

# Default to the source changelog version. CI for branch/PR builds must not
# downgrade a release branch by reusing the previous GitHub release tag.
release_tag="$CHANGELOG_BASE_VERSION"

# Get changelog notes (line 3 to before the -- line)
CHANGELOG_NOTES=$(sed -n '3,/^ -- /p' "$changelog" | sed '$d' | sed 's/^[ \t]*//;s/[ \t]*$//')

# Only release/tag builds are allowed to override changelog values from GitHub
# release metadata. Push and pull_request builds should validate the branch as-is.
if [[ "$GITHUB_EVENT_NAME" == "release" ]] || [[ -n "$GITHUB_REF" && "$GITHUB_REF" == refs/tags/* ]]; then
    REPO_OWNER=$(echo $repository | cut -d '/' -f1)
    REPO_NAME=$(echo $repository | cut -d '/' -f2)

    if [[ -n "$GITHUB_REF" && "$GITHUB_REF" == refs/tags/* ]]; then
        TAG_NAME=${GITHUB_REF#refs/tags/}
        RELEASE_INFO=$(curl -s "https://api.github.com/repos/${REPO_OWNER}/${REPO_NAME}/releases/tags/${TAG_NAME}")
    else
        RELEASE_INFO=$(curl -s "https://api.github.com/repos/${REPO_OWNER}/${REPO_NAME}/releases/latest")
    fi

    if [[ -n "$RELEASE_INFO" ]]; then
        RELEASE_TAG=$(echo "$RELEASE_INFO" | grep -o '"tag_name": "[^"]*"' | cut -d'"' -f4 | sed 's/^v//')
        RELEASE_BODY=$(echo "$RELEASE_INFO" | grep -o '"body": "[^"]*"' | cut -d'"' -f4 | sed 's/\\n/\n/g; s/\\r//g')

        if ! is_empty_or_whitespace "$RELEASE_TAG"; then
            release_tag="$RELEASE_TAG"
            echo "release_tag from GitHub release: $release_tag"
        fi

        if ! is_empty_or_whitespace "$RELEASE_BODY"; then
            package_clog="$RELEASE_BODY"
            echo "package_clog from GitHub release: $package_clog"
        fi
    fi
fi

is_empty_or_whitespace "$release_tag" && release_tag="$CHANGELOG_BASE_VERSION"
is_empty_or_whitespace "$package_clog" && package_clog="$CHANGELOG_NOTES"
is_empty_or_whitespace "$package_clog" && package_clog='Update package'

package_version="$release_tag+$DISTRIB~$RELEASE"
current_version=$(dpkg-parsechangelog -l "$changelog" -S Version 2>/dev/null || echo "$CHANGELOG_VERSION")

echo "release_tag: $package_version"
echo "package_clog: $package_clog"

if dpkg --compare-versions "$package_version" eq "$current_version"; then
    echo "Changelog already has target package version; skipping dch update."
elif dpkg --compare-versions "$package_version" lt "$current_version"; then
    echo "Target package version is lower than current changelog version; starting a distro-specific changelog entry."
    dch --package $owner --newversion "$package_version" --distribution $CODENAME --force-bad-version -- "$package_clog"
else
    dch --package $owner --newversion "$package_version" --distribution $CODENAME -- "$package_clog"
fi
end_group

start_group Show log
echo $control
cat $control || true
echo $controlin
cat $controlin || true
echo $rules
cat $rules || true
end_group

start_group Show changelog
cat $changelog
end_group

start_group Show package changelog
echo $package_clog
end_group

start_group log GPG key before build
gpg --list-secret-keys --keyid-format=long
end_group

start_group Building primary ductn package
dpkg-parsechangelog
# shellcheck disable=SC2086
dpkg-buildpackage --force-sign || dpkg-buildpackage --force-sign -d
# shellcheck disable=SC2086
dpkg-buildpackage --force-sign -S || dpkg-buildpackage --force-sign -S -d
end_group

# ductn-lar và ductn-m2 đã tách sang repo riêng (diepxuan/ductn-lar,
# diepxuan/ductn-m2) và build trong submodule tương ứng của PPA. Lý do tách:
# chúng giữ version cố định 1.0.0+ppa~1 ở đây, nên reprepro bỏ qua mọi lần
# rebuild sau lần đầu ("Skipping inclusion ... as it has already ...") và
# chúng chỉ lên được 4/10 codename. Chỉ còn ductn-ll build tại chỗ.
for package_source in "$pwd_dir/packages/ductn-ll"; do
    if [[ ! -f "$package_source/debian/changelog" ]]; then
        error "Missing package source: $package_source"
        exit 1
    fi

    start_group "Building independent package $(basename "$package_source")"
    (
        cd "$package_source"

        # Ghim version theo codename giống ductn/lar/m2.
        #
        # Không ghim thì ductn-ll build ra 1:1.0.0+ppa~1 cố định mọi lần.
        # reprepro khoá theo (package, version, codename) nên lần sau bỏ qua,
        # và tệ hơn: các codename đã có bản khác (5.7.0+ubuntu~22.04 ở jammy,
        # 5.7.0+ubuntu~24.04 ở noble, 5.7.0+ubuntu~25.04 ở plucky) thì artifact
        # cũ trùng tên file pool với nội dung khác, includedeb fail:
        #   size expected: 1456, got: 1300
        # (đã gặp ở run 49981945775, job publish management).
        # GIỮ nguyên version trong changelog rồi NỐI thêm, không cắt phần
        # "+ppa~1". Cắt đi thì thành 1:1.0.0+debian~12, mà dpkg xếp
        #   1:1.0.0+debian~12  <  1:1.0.0+ppa~1   ("debian" < "ppa")
        # nên các codename đang có 1:1.0.0+ppa~1 (bullseye, bookworm, trixie,
        # focal) sẽ KHÔNG nâng cấp — publish xong mà apt vẫn giữ bản cũ.
        # Nối thêm vào bản hiện tại thì cao hơn cả 1:1.0.0+ppa~1 lẫn
        # 5.7.0+ubuntu~.. (nhờ epoch 1), đã kiểm bằng dpkg --compare-versions.
        base_version=$(head -n 1 debian/changelog | awk '{print $2}' | tr -d '()')
        ll_version="${base_version}+${DISTRIB}~${RELEASE}"
        echo "ductn-ll version: $ll_version"
        dch --package ductn-ll \
            --newversion "$ll_version" \
            --distribution "$CODENAME" \
            --force-bad-version \
            "Rebuild for $CODENAME"

        dpkg-parsechangelog
        dpkg-buildpackage --force-sign || dpkg-buildpackage --force-sign -d
        dpkg-buildpackage --force-sign -S || dpkg-buildpackage --force-sign -S -d
    )
    end_group
done

start_group Move build artifacts
regex='^php.*(.deb|.ddeb|.buildinfo|.changes|.dsc|.tar.xz|.tar.gz|.tar.[[:alpha:]]+)$'
regex='.*(.deb|.ddeb|.buildinfo|.changes|.dsc|.tar.xz|.tar.gz|.tar.[[:alpha:]]+)$'
mkdir -p $dists_dir

while read -r file; do
    mv -vf "$source_dir/$file" "$dists_dir/" || true
done < <(ls $source_dir/ | grep -E $regex)

while read -r file; do
    mv -vf "$pwd_dir/$file" "$dists_dir/" || true
done < <(ls $pwd_dir/ | grep -E $regex)

while IFS= read -r file; do
    mv -vf "$file" "$dists_dir/"
done < <(find "$pwd_dir/packages" -maxdepth 1 -type f | grep -E $regex || true)

ls -la $dists_dir
end_group

start_group Publish Package to Launchpad

# dput lên Launchpad đang TẮT. Lý do:
#   - Bước dput fail với "Please consult dput.cf(5)" cho mọi source.changes
#     (xem log run 49106867787), nên nó chỉ tạo warning, không publish được gì.
#   - Kênh publish thật là reprepro trong diepxuan/.github
#     (debian-package-ppa.yml), không phải Launchpad.
# Bật lại bằng cách đặt biến DPUT_ENABLED=true khi chạy build.sh.
DPUT_ENABLED=${DPUT_ENABLED:-false}

if [[ "${DPUT_ENABLED}" != "true" ]]; then
    echo "dput is disabled (DPUT_ENABLED=${DPUT_ENABLED}); skipping Launchpad upload."
    echo "Publishing is handled by reprepro in diepxuan/.github instead."
    end_group
    exit 0
fi

case "${GITHUB_EVENT_NAME:-local}" in
    push|release|workflow_dispatch)
        ;;
    *)
        echo "Validation build only; skipping dput for event: ${GITHUB_EVENT_NAME:-local}"
        end_group
        exit 0
        ;;
esac

cat | tee ~/.dput.cf <<-EOF
[caothu91ppa]
fqdn = ppa.launchpad.net
method = ftp
incoming = ~caothu91/ubuntu/ppa/
login = anonymous
allow_unsigned_uploads = 0
EOF

# package=$(ls -a $dists_dir | grep _source.changes | head -n 1)

# [[ -n $package ]] &&
#     package=$dists_dir/$package &&
#     [[ -f $package ]] &&
#     dput caothu91ppa $package || true

shopt -s nullglob
source_changes=("$dists_dir"/*_source.changes)

if [[ ${#source_changes[@]} -eq 0 ]]; then
    error "No source changes files were generated; refusing to publish."
    exit 1
fi

dput_failures=0
for package in "${source_changes[@]}"; do
    if ! dput caothu91ppa "$package"; then
        echo "::warning::dput failed for $(basename "$package")"
        dput_failures=$((dput_failures + 1))
    fi
done

if [[ $dput_failures -gt 0 ]]; then
    echo "::warning::$dput_failures package upload(s) failed; build remains successful."
fi
end_group
