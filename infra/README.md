# infra/

Infrastructure as code at the scale this project actually warrants: one instance, one
bucket, one role. No Terraform, no CDK — see the note at the bottom.

| File | What it is |
|---|---|
| `iam-policy.json` | Permissions attached to the recorder's EC2 instance role |
| `user-data.sh` | Provisioning script pasted into EC2 launch → Advanced → User data |
| `recorder@.service` | systemd template unit, one instance per venue |

## The IAM policy, and why it looks like this

Attached to `recorder-instance-role`, assumed by the EC2 instance. **No access keys are
ever written to disk** — the instance obtains temporary credentials from the instance
metadata service, and they rotate automatically. Long-lived keys in a file on the box is
the most common beginner mistake and the one reviewers notice first.

Three deliberate choices:

**Scoped to one bucket.** Not `arn:aws:s3:::*`. If the recorder is compromised or buggy,
the blast radius is one bucket of public market data.

**No `s3:DeleteObject`.** The recorder writes and reads; it never deletes. A role that
cannot delete cannot destroy the tape through a bug, and the tape is irreplaceable —
you cannot re-record a fortnight that has already happened. Local cleanup after upload is
a filesystem operation and needs no S3 permission at all.

**Two statements, two ARN forms.** Bucket-level actions (`ListBucket`,
`GetBucketLocation`) target the bucket ARN with no suffix. Object-level actions
(`PutObject`, `GetObject`, `AbortMultipartUpload`) target `bucket/*`. Mixing the two
forms is why most hand-written S3 policies fail with AccessDenied on one operation while
another works.

`AbortMultipartUpload` is included so a failed large upload can clean up its own parts
rather than leaving them to accrue storage charges indefinitely.

## Verifying the role works

On the instance, with no credentials configured anywhere:

```bash
aws s3 ls s3://pm-recorder-av7391/
echo hello | aws s3 cp - s3://pm-recorder-av7391/meta/hello.txt
```

If both succeed, the instance role is correct. If either fails, fix it before the
recorder starts — an uploader that cannot write discovers this at the worst moment.

## Why no Terraform

One instance, one bucket, one role. A Terraform module would be more code than the
infrastructure it describes, and a module the author half-understands is worse than a
committed policy document and a provisioning script that can be read in full.

Stating that plainly is the honest answer at this scale. The pieces here are complete and
reproducible: anyone can recreate the environment from this directory.
