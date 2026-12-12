#!/usr/bin/env bash
# Extract only into a new private directory, without changing the OS package set.
set -euo pipefail
target=${1:?Supply a fresh compatibility directory}
mkdir -- "$target"
cd -- "$target"
for part in \
    universe/g/gcc-7/libgfortran4_7.5.0-6ubuntu2_amd64.deb \
    main/g/gcc-12/libquadmath0_12.3.0-1ubuntu1~22.04.3_amd64.deb \
    main/n/ncurses/libtinfo5_6.1-1ubuntu1.18.04.1_amd64.deb
do
    curl -fSL --retry 3 "https://archive.ubuntu.com/ubuntu/pool/$part" -o "${part##*/}"
done
sha256sum -c - <<'HASHES'
9191a744ea8e1cb877c26bfb1cb6efa06305be49c7053eecfee5f1037a8005d5  libgfortran4_7.5.0-6ubuntu2_amd64.deb
c4c59e67e76674c8c494ce5e0415b71d770a759b48893c0d3cbabddceeb690b2  libquadmath0_12.3.0-1ubuntu1~22.04.3_amd64.deb
f7a59966bba0f997dd1bee0994c43cd563026a81e791cacc6540a2a8c9a49e53  libtinfo5_6.1-1ubuntu1.18.04.1_amd64.deb
HASHES
for package in *.deb; do dpkg-deb -x "$package" .; done
test -f usr/lib/x86_64-linux-gnu/libgfortran.so.4
printf '%s\n' "$PWD/usr/lib/x86_64-linux-gnu"
