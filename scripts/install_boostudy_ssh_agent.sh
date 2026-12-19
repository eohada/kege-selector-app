#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
install -Dm0755 "$repo_dir/scripts/ops/boostudy_ssh_agent.py" "$HOME/.local/libexec/boostudy-ssh-agent"
install -Dm0644 "$repo_dir/ops/systemd/user/boostudy-ssh-agent.service" "$HOME/.config/systemd/user/boostudy-ssh-agent.service"
systemctl --user daemon-reload
systemctl --user enable --now boostudy-ssh-agent.service
