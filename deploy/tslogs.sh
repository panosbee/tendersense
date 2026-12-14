#!/usr/bin/env bash
# TenderSense — ζωντανά logs σε 5 panes (tmux).
# Χρήση:  ssh -t hetzner "bash /var/www/tendersense/deploy/tslogs.sh"
# Detach: Ctrl+B  D   |   Ξαναμπαίνεις με την ίδια εντολή

SESSION="tslogs"
tmux kill-session -t "$SESSION" 2>/dev/null
tmux new-session -d -s "$SESSION"

# 1 ─ APP: τα πάντα (requests, agents, errors)
tmux send-keys "journalctl -u tendersense.service -f --no-pager" C-m

# 2 ─ ΜΗΧΑΝΙΣΜΟΙ: scheduler + Γ0-Γ3 + TED + market pulse + προβλέψεις
tmux split-window -h
tmux send-keys "journalctl -u tendersense.service -f --no-pager | grep --line-buffered -iE 'scheduler|G0|G1|G2|G3|ted|lead-?time|graph|identifier|market.?pulse|hypothes|forecast'" C-m

# 3 ─ ΠΡΟΣΒΑΣΗ: ποιος μπαίνει (όλοι)
tmux select-pane -L
tmux split-window -v
tmux send-keys "tail -f /var/log/nginx/access.log" C-m

# 4 ─ ΣΦΑΛΜΑΤΑ nginx
tmux select-pane -R
tmux split-window -v
tmux send-keys "tail -f /var/log/nginx/error.log" C-m

# 5 ─ NOVA + LOGINS: η Nova IP και κάθε login
tmux select-pane -L
tmux split-window -v
tmux send-keys "tail -f /var/log/nginx/access.log | grep --line-buffered -E '80.245.166.10|POST /api/auth/login'" C-m

tmux select-layout tiled
tmux set-option status-right "TenderSense logs — Ctrl+B D για detach"
tmux attach -t "$SESSION"
