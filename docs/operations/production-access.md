# Production access and deployment

## Operator SSH profiles

Use the existing OpenSSH profiles in `/home/eohada/.ssh/config`:

- `boostudy-admin` is the current production server, `prod-01.boostudy.ru` at `194.190.70.135`, accessed as `boostudy-admin` with the already installed key `~/.ssh/boostudy_new_ed25519` and agent socket `~/.ssh/boostudy-agent.sock`.
- `boostudy-prod` remains the old recovery server at `72.56.239.25`. Never repoint this alias to the new host.

The new host currently has no local DNS answer for `prod-01.boostudy.ru`, so
the SSH profile connects to the verified IP and pins the existing host key
under that IP. After every new independent session, verify both server identity
and administrative access:

```bash
ssh -G boostudy-admin
ssh -o ControlMaster=no -o ControlPath=none boostudy-admin \
  'hostname -f; hostname -I; sudo -n whoami'
```

Expected output includes `prod-01.boostudy.ru`, `194.190.70.135`, and `root`.
For the recovery server, use `ssh -G boostudy-prod` and verify
`hostname -I` includes `72.56.239.25`. Use `sudo -n` for administrative
commands; do not use `sudo -v`.

Do not generate, replace, copy, or disclose the working SSH keys. Keep strict
host-key checking enabled, do not connect around the aliases, and do not
change SSH or firewall policy as a workaround.

The operator agent is managed by the user service `boostudy-ssh-agent`.
Install it from the infrastructure checkout with:

```bash
bash scripts/install_boostudy_ssh_agent.sh
```

After the agent starts or the user session restarts, load the existing keys
in a local terminal. Enter their passphrases only at the terminal prompts:

```bash
SSH_AUTH_SOCK="$HOME/.ssh/boostudy-agent.sock" ssh-add \
  "$HOME/.ssh/boostudy_new_ed25519" "$HOME/.ssh/boostudy_ed25519"
SSH_AUTH_SOCK="$HOME/.ssh/boostudy-agent.sock" ssh-add -l
```

The service refuses to replace a live socket or a non-socket file. It removes
only an owned, confirmed stale socket. Keys are held in the agent's memory;
the service never stores passphrases or loads keys on its own.

## GitHub Actions

The manual workflow `.github/workflows/deploy.yml` uses the pinned target IP
`194.190.70.135`, expects remote hostname `prod-01.boostudy.ru`, and requires
the existing repository secrets `SSH_PRIVATE_KEY` and `SSH_KNOWN_HOSTS`. The
known-hosts secret must pin the verified host key under `194.190.70.135`.
This CI credential is separate from the local operator agent and must already
be provisioned for `boostudy-admin` with only the required `sudo -n` deploy
access. Do not copy the local private key into CI or add a new key as part of
routine deployment.

The workflow is manually triggered and serialized. It checks the remote
hostname and interface IP, verifies the active web revision, and refuses
runtime changes that could desynchronize workers, Beat, or the poller. It
compares the candidate helper SHA with the installed
`/usr/local/sbin/boostudy-deploy-bluegreen` and fails closed on a mismatch; it
does not upload or replace the installed helper. Deployment runs through
the persistent async entrypoint, then waits for that systemd unit and checks
public `/ready` and `/health`:

```bash
sudo -n /usr/local/sbin/boostudy-release-async start deploy \
  --branch <ref> --sha <commit>
```

Keep the previous web slot and image available for the 10–15 minute safety
window. Use the server-side rollback command from the
[Blue-Green runbook](blue-green-deploy.md) if the post-switch checks fail.
