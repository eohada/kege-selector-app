  function toggleVisualTracer() {
    const win = document.getElementById('tracer-window');
    const isHidden = !win || win.classList.contains('hidden') || win.dataset.isMinimized === 'true' || win.style.display === 'none' || win.style.opacity === '0';
    if (isHidden) {
      openWindow('tracer-window');
    } else {
      if (window.windowManager && win) {
        window.windowManager.bringToFront(win);
      }
    }
  }
