# AWS Day Zero — exact steps

Written for someone who has never deployed to AWS. Console-first, because on day zero
clicking is faster than debugging CLI credentials. Roughly 60–90 minutes.

Do these **in this order**. The first three exist because the expensive AWS mistakes are
made in week one, and the fourth exists because a brand-new account can carry limits that
take a business day to lift — you want to discover that today, not on the 17th.

---

## 0. Before AWS — the thing with an external dependency

**Start the Kalshi account and API key now, in another tab, before step 1.**

Kalshi's WebSocket requires API-key headers at the handshake *even for market data*
(`wss://external-api-ws.kalshi.com/`). Account creation and identity verification are not
instant and are not under your control. Everything else in this document you can compress
if you fall behind. This you cannot.

1. Create the Kalshi account, complete identity verification.
2. Generate an **RSA API key pair**. You get the private key **once** — save it
   immediately. You will put it on the instance in step 8, never in git.
3. While it processes, come back here.

---

## 1. Billing alarm — $25 → email. Before launching anything.

This is first because an alarm you set after a mistake is not an alarm.

1. Sign in as root (this is one of only two times you use root).
2. Top-right account menu → **Billing and Cost Management** → **Billing preferences** →
   tick **Receive AWS Free Tier alerts** and **Receive CloudWatch billing alerts**. Save.
3. Switch region to **us-east-1** (billing metrics only exist there — this trips
   everyone).
4. **CloudWatch** → **Alarms** → **Create alarm** → **Select metric** → **Billing** →
   **Total Estimated Charge** → `USD`.
5. Statistic **Maximum**, period **6 hours**, condition **Greater than 25**.
6. Notification → **Create new topic** → name `billing-alerts`, your email → Create.
7. Name the alarm `billing-over-25`. Create.
8. **Check your inbox and click the SNS confirmation link.** An unconfirmed subscription
   sends nothing. This is the single most common way this step silently fails.

Expected steady-state spend is ~$16/month, so $25 is a real signal, not noise.

---

## 2. IAM user with MFA — then never use root again

1. **IAM** → **Users** → **Create user** → name e.g. `abhiram-admin`, tick
   *Provide user access to the console*.
2. Attach policy directly: `AdministratorAccess`.
3. Create. Save the sign-in URL (`https://<account-id>.signin.aws.amazon.com/console`).
4. Open the new user → **Security credentials** → **Assign MFA device** → authenticator
   app.
5. Also enable MFA on **root**, then sign out of root and stop using it.

From here on, sign in as `abhiram-admin`.

---

## 3. S3 bucket — before the instance, because the role points at it

1. **S3** → **Create bucket**.
2. Name: `pm-recorder-<something-unique>` (bucket names are globally unique; add a random
   suffix). Write the exact name down — it goes in the IAM policy and the env file.
3. Region: **us-east-1**.
4. **Block all public access: ON** (default — leave it).
5. **Bucket versioning: Enable.** Cheap insurance against a bad overwrite.
6. Create.
7. Open the bucket → **Management** → **Create lifecycle rule** → name `to-glacier-ir`,
   apply to all objects → **Transition current versions** → *Glacier Instant Retrieval*
   after **30** days. Create.

---

## 4. IAM role for the instance — scoped to one bucket

**Never put access keys on the instance.** An instance role is both safer and, in a
README, the detail that says you have done this before.

1. **IAM** → **Policies** → **Create policy** → **JSON** tab → paste, replacing the
   bucket name:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListOwnBucket",
      "Effect": "Allow",
      "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
      "Resource": "arn:aws:s3:::pm-recorder-CHANGEME"
    },
    {
      "Sid": "ReadWriteOwnObjects",
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:GetObject", "s3:AbortMultipartUpload"],
      "Resource": "arn:aws:s3:::pm-recorder-CHANGEME/*"
    }
  ]
}
```

   Name it `recorder-s3-policy`. Note there is **no `s3:DeleteObject`** — the recorder has
   no reason to delete, and a role that cannot delete cannot lose you data through a bug.

2. **IAM** → **Roles** → **Create role** → *AWS service* → **EC2** → attach
   `recorder-s3-policy` → name `recorder-instance-role`.

3. Commit this JSON to the repo at `infra/iam-policy.json`. It is your infrastructure-as-
   code at the honest scale.

---

## 5. Key pair and security group

**Key pair:** EC2 → **Key Pairs** → **Create key pair** → name `recorder`, type
**ed25519**, format **.pem**. It downloads once. Then:

```bash
mkdir -p ~/.ssh && mv ~/Downloads/recorder.pem ~/.ssh/ && chmod 400 ~/.ssh/recorder.pem
```

**Security group:** EC2 → **Security Groups** → **Create**, name `recorder-sg`:

| Type | Port | Source | Why |
|---|---|---|---|
| SSH | 22 | **My IP** | never `0.0.0.0/0` |
| HTTP | 80 | Anywhere | only if you end up serving from the box |
| HTTPS | 443 | Anywhere | same |

Outbound: leave the default allow-all.

If you follow the review's advice and host the public page as a static file instead of
on this instance, **drop the 80/443 rules entirely** and the box has exactly one open
port. That is a better sentence in the README and a smaller attack surface.

Your home IP will change. When SSH suddenly hangs, this is why — edit the rule.

---

## 6. Launch the instance

EC2 → **Launch instance**:

- Name: `recorder`
- AMI: **Amazon Linux 2023**, architecture **arm64** (matches Graviton)
- Instance type: **t4g.small**
- Key pair: `recorder`
- Network → **Select existing security group** → `recorder-sg`
- Storage: **20 GiB gp3**
- **Advanced details** → **IAM instance profile** → `recorder-instance-role`
- **Advanced details** → **User data** → paste the script from §7

Launch.

> **If the launch fails with a vCPU limit error** — this is exactly why you are doing it
> today. EC2 → **Limits** → search *Running On-Demand Standard instances* → **Request
> limit increase**. Turnaround is usually hours but can be a business day. Nothing else
> in the project is blocked meanwhile.

**Elastic IP:** EC2 → **Elastic IPs** → **Allocate** → **Associate** with `recorder`.
Free while attached to a running instance, charged when idle. This is why the address
survives a reboot.

---

## 7. `infra/user-data.sh`

Commit this to the repo. It is the whole of your provisioning.

```bash
#!/bin/bash
set -euxo pipefail

dnf -y update
dnf -y install python3.12 python3.12-pip git tmux htop chrony zstd

# Timestamps are the measurement instrument. Discipline the clock first.
systemctl enable --now chronyd
chronyc add server 169.254.169.123 iburst   # Amazon Time Sync, link-local
chronyc makestep

install -d -o ec2-user -g ec2-user /opt/recorder
sudo -u ec2-user python3.12 -m venv /opt/recorder/.venv
sudo -u ec2-user /opt/recorder/.venv/bin/pip install --upgrade pip

# Journald: keep logs bounded so they cannot fill the disk you need for tape.
mkdir -p /etc/systemd/journald.conf.d
cat >/etc/systemd/journald.conf.d/99-recorder.conf <<'EOF'
[Journal]
SystemMaxUse=500M
EOF
systemctl restart systemd-journald
```

Verify the clock after boot — if this is wrong, every cross-venue number is wrong:

```bash
chronyc tracking     # look at "System time" and "Last offset"
chronyc sources -v
```

Log the offset daily. `PREREGISTRATION.md` §3.1 commits you to reporting cross-venue
timing as uncertain rather than as fact, and this is the evidence behind that sentence.

---

## 8. Connect, and put the Kalshi key on the box

```bash
ssh -i ~/.ssh/recorder.pem ec2-user@<elastic-ip>
```

Secrets live in one root-only file, never in git:

```bash
sudo install -d -m 700 /etc/recorder
sudo tee /etc/recorder/kalshi_key.pem >/dev/null   # paste the private key, then Ctrl-D
sudo chmod 600 /etc/recorder/kalshi_key.pem

sudo tee /etc/recorder/env >/dev/null <<'EOF'
KALSHI_KEY_ID=...
KALSHI_PRIVATE_KEY_PATH=/etc/recorder/kalshi_key.pem
S3_BUCKET=pm-recorder-CHANGEME
AWS_DEFAULT_REGION=us-east-1
EOF
sudo chmod 600 /etc/recorder/env
```

Add `/etc/recorder/` to your mental model of "things that are not in the repo," and put a
`.env.example` in the repo instead so the README is reproducible.

Confirm the instance role works — no keys anywhere:

```bash
aws s3 ls s3://pm-recorder-CHANGEME/
echo hello | aws s3 cp - s3://pm-recorder-CHANGEME/meta/hello.txt
```

If that succeeds with no credentials configured, the role is correct.

**Develop on the box** (`tmux` + your editor over SSH), so closing your laptop never
matters.

---

## 9. Ten minutes of Kalshi messages, then stop

The brief's day-zero finish line: connect, print raw messages, watch for ten minutes,
build nothing.

What to actually look for while watching — each of these is a question you would
otherwise answer on day nine:

- Do `orderbook_delta` messages carry the sequence field, and does it increment by one?
- How many markets can one subscription hold before error 26? (Undocumented. Find the
  ceiling now.)
- What is the inter-message interval on a quiet contract vs a busy one? That distribution
  sets `T_STALE` in the pre-registration.
- Does the reconstructed **YES ask** (`1 − best_no_bid`, where the best NO bid is the
  **last** element of the ascending `no_dollars` array) match what kalshi.com displays?

Write down what you see. That is `T_STALE`'s evidence and the start of the "what broke"
log.

---

## Cost sanity

| Item | Monthly |
|---|---|
| EC2 t4g.small on-demand | ~$12.26 |
| EBS gp3 20 GB | ~$1.60 |
| S3 ~35 GB | ~$0.81 |
| S3 PUTs | ~$0.01 |
| CloudWatch alarm + SNS | ~$0.12 |
| Elastic IP (while attached) | $0.00 |
| EC2 → S3 same-region transfer | $0.00 |
| **Total** | **~$15** |

About **$11** for a 20-day project if you terminate afterwards.

Do **not** download the ~35 GB at the end — that is ~$3 of egress for no benefit. Query S3
in place with DuckDB (`httpfs`), which is also the reproducibility story.

---

## Teardown, when the recording is done

Terminate the instance, **release the Elastic IP** (it bills when unattached), delete the
CloudWatch alarm. Keep the bucket — it is the reproducible artifact the README points at.
