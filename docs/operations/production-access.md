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

## Production release

Use the [Blue-Green runbook](blue-green-deploy.md). The installed async entrypoint
requires a qualified immutable image, an accepted revision and the global release
lock. Verify the installed helper against the matching integration source.
The infrastructure checkout is not an application release source.

The GitHub workflow is a separate manual entrypoint and cannot bypass the
server-side qualification and acceptance gates. Do not copy the local private
SSH key to CI. Do not change SSH or firewall policy to work around a failure.

Keep the previous Web slot and images available during the 10–15 minute
observation window. Use the runbook's coordinated rollback if checks fail.
