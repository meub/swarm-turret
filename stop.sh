# Stop the turret server. SIGTERM (not kill -9) so the shutdown handler finishes
# any shot and makes the servos go limp. Prefer `sudo systemctl stop swarm-turret`
# when it runs as the service; this also covers a server started with start.sh.
pkill -TERM -f "swarm-turret/.venv/bin/python app.py" || echo "Turret server not running"
