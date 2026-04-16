#!/bin/bash
# Launch TensorBoard to monitor all training runs
#
# Usage: ./launch_tensorboard.sh [port]
# Default port: 6006
#
# Open in browser: http://localhost:6006

PORT="${1:-6006}"
LOG_DIR="$HOME/devel/ws_aic_dexter/src/dexter/outputs/train"

if [ ! -d "${LOG_DIR}" ]; then
    echo "Error: Log directory not found: ${LOG_DIR}"
    echo "Make sure you've run training scripts first!"
    exit 1
fi

echo "=========================================="
echo "Launching TensorBoard"
echo "=========================================="
echo "Port: ${PORT}"
echo "Log directory: ${LOG_DIR}"
echo ""
echo "Open in browser: http://localhost:${PORT}"
echo ""
echo "Press Ctrl+C to stop TensorBoard"
echo "=========================================="

cd ~/devel/ws_aic_dexter/src/dexter

pixi run tensorboard --logdir=${LOG_DIR} --port=${PORT} --bind_all
