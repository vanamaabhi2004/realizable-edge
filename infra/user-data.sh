#!/bin/bash
# EC2 user-data for the recorder box. Amazon Linux 2023, arm64, t4g.small.
# Paste into: Launch instance -> Advanced details -> User data.
#
# Runs once, as root, on first boot. Everything is logged to
# /var/log/recorder-provision.log so a failure is diagnosable rather than silent.
#
# Deliberately NOT using `set -e`: a missing optional package should not abort
# provisioning and leave a half-built box. Each step reports its own outcome.
 
exec > >(tee -a /var/log/recorder-provision.log) 2>&1
set -x
echo "=== recorder provisioning started: $(date -u +%FT%TZ) ==="
 
# ---------------------------------------------------------------------------
# Packages
# ---------------------------------------------------------------------------
dnf -y update
dnf -y install git tmux htop chrony zstd jq gcc
 
# AL2023's default python3 is not necessarily 3.12. Take the newest available and
# record which one we got -- the venv must be built from a known interpreter, and
# "it worked on my laptop" is not a deployment strategy.
PYBIN=""
for cand in python3.13 python3.12 python3.11 python3; do
    if dnf -y install "${cand}" "${cand}-pip" 2>/dev/null || command -v "$cand" >/dev/null 2>&1; then
        if command -v "$cand" >/dev/null 2>&1; then PYBIN="$(command -v "$cand")"; break; fi
    fi
done
echo "PYTHON_SELECTED=${PYBIN}"
"$PYBIN" --version
 
# ---------------------------------------------------------------------------
# Clock. Timestamps ARE the measurement instrument -- local_ts is what every
# cross-venue comparison in this study is built on. If the clock is wrong or
# undisciplined, every divergence duration is wrong and nothing will say so.
# AL2023 ships chrony pointed at the Amazon Time Sync link-local address already;
# add it only if absent, so we do not create a duplicate source.
# ---------------------------------------------------------------------------
if ! grep -qs '169.254.169.123' /etc/chrony.conf; then
    echo "server 169.254.169.123 prefer iburst minpoll 4 maxpoll 4" >> /etc/chrony.conf
fi
systemctl enable --now chronyd
sleep 5
chronyc makestep || true
chronyc tracking || true
chronyc sources -v || true
 
# ---------------------------------------------------------------------------
# Application directory and virtualenv, owned by ec2-user (never run as root)
# ---------------------------------------------------------------------------
install -d -o ec2-user -g ec2-user /opt/recorder
sudo -u ec2-user "$PYBIN" -m venv /opt/recorder/.venv
sudo -u ec2-user /opt/recorder/.venv/bin/pip install --upgrade pip wheel
 
# Secrets directory: root-only, never in git. Empty for now -- both venues are
# read with no credentials, and this exists only in case that ever changes.
install -d -m 700 /etc/recorder
 
# ---------------------------------------------------------------------------
# Bound the journal. 20 GB of EBS is shared between logs and market data tape;
# an unbounded journal quietly eating the disk is a failure mode that presents
# as "the recorder stopped writing" nine days in.
# ---------------------------------------------------------------------------
mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/99-recorder.conf <<'EOF'
[Journal]
SystemMaxUse=500M
SystemMaxFileSize=50M
EOF
systemctl restart systemd-journald
 
# ---------------------------------------------------------------------------
# Reachability check, recorded at provision time. This is the moment we find out
# whether the box can see both venues -- the exact thing an Indian ISP blocks.
# ---------------------------------------------------------------------------
{
    echo "--- venue reachability at $(date -u +%FT%TZ) ---"
    curl -s -o /dev/null -w "kalshi     HTTP:%{http_code}  %{time_total}s\n" \
        https://external-api.kalshi.com/trade-api/v2/exchange/status
    curl -s -o /dev/null -w "polymarket HTTP:%{http_code}  %{time_total}s\n" \
        https://clob.polymarket.com/markets
} | tee /home/ec2-user/venue-reachability.txt
chown ec2-user:ec2-user /home/ec2-user/venue-reachability.txt
 
echo "=== recorder provisioning finished: $(date -u +%FT%TZ) ==="