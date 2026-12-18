#!/bin/bash
trap 'exit 0' TERM INT
BASE=/home/container
V=$BASE/vnc
mkdir -p "$V"
LOG=$V/boot.log
exec >>"$LOG" 2>&1
echo "===== fmch boot $(date -u)"

PR=$V/proot; R=$V/alpine
chmod +x "$PR" 2>/dev/null
P() { "$PR" -0 -r "$R" -b /proc -b /dev -b /etc/resolv.conf -w /root /bin/sh -c "$1"; }
mkdir -p "$R/root"
cp -f "$V/start.sh" "$R/root/start.sh"
chmod +x "$R/root/start.sh" 2>/dev/null

if [ ! -x "$R/bin/sh" ]; then
  echo "-- fetch alpine rootfs $(date -u)"
  mkdir -p "$R"
  curl -sSL -o /tmp/alpine.tgz https://dl-cdn.alpinelinux.org/alpine/v3.20/releases/x86_64/alpine-minirootfs-3.20.9-x86_64.tar.gz
  echo "   rootfs $(stat -c%s /tmp/alpine.tgz 2>/dev/null) B"
  tar -xzf /tmp/alpine.tgz -C "$R" && echo "   extracted OK"
  P 'apk add --no-cache xvfb x11vnc novnc websockify openbox ttf-dejavu font-noto-cjk dbus xterm firefox-esr 2>&1 | tail -3'
  rm -f /tmp/alpine.tgz
fi

CF=$V/cloudflared
if [ ! -x "$CF" ]; then
  echo "-- download cloudflared"
  curl -sSL -o "$CF" https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64
  chmod +x "$CF"
  echo "   cf $(stat -c%s "$CF" 2>/dev/null) B"
fi
if ! pgrep -f "cloudflared tunnel" >/dev/null; then
  echo "-- start tunnel $(date -u)"
  setsid nohup "$CF" tunnel --no-autoupdate --loglevel info --metrics 127.0.0.1:20240 run --token "$(cat "$V/cf_token.txt")" >>"$V/cf.log" 2>&1 &
  sleep 12
  grep -h "Registered tunnel connection\|ERR" "$V/cf.log" 2>/dev/null | tail -4
fi

echo "-- foreground desktop stack $(date -u)"
exec "$PR" -0 -r "$R" -b /proc -b /dev -b /etc/resolv.conf -w /root /bin/sh /root/start.sh
