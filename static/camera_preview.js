// A viewer asks for the next image only after displaying the previous one.
// There is no multipart backlog: a slow client skips to the newest JPEG.
let previewController = null;
let displayedUrl = null;
let statsRunning = false;
let statsGeneration = 0;
let cameraBusy = false;
let detectBusy = false;
let lastDisplayedAt = 0;
let browserFrames = [];
const waitPreview = ms => new Promise(resolve => setTimeout(resolve, ms));

function clearPreview() {
  if (previewController) previewController.abort();
  previewController = null;
  const image = document.getElementById('videoFeed');
  image.removeAttribute('src');
  image.style.display = 'none';
  if (displayedUrl) URL.revokeObjectURL(displayedUrl);
  displayedUrl = null;
  browserFrames = [];
  lastDisplayedAt = 0;
}

async function startPreviewLoop() {
  clearPreview();
  const owner = new AbortController();
  previewController = owner;
  let sequence = 0;
  while (!owner.signal.aborted && cameraActive) {
    if (document.hidden) {
      await waitPreview(250);
      continue;
    }
    const requestController = new AbortController();
    const cancel = () => requestController.abort();
    owner.signal.addEventListener('abort', cancel, {once: true});
    const timer = setTimeout(cancel, 5000);
    let nextUrl = null;
    try {
      const response = await fetch('/camera_frame?after=' + sequence, {
        cache: 'no-store', signal: requestController.signal
      });
      if (response.status === 204) {
        await waitPreview(50);
        continue;
      }
      if (response.status === 409) {
        cameraActive = false;
        detectionActive = false;
        renderCameraState();
        break;
      }
      if (!response.ok) throw new Error('Không nhận được ảnh camera');
      const blob = await response.blob();
      if (owner.signal.aborted) break;
      nextUrl = URL.createObjectURL(blob);
      const decoded = new Image();
      decoded.src = nextUrl;
      await decoded.decode();
      if (owner.signal.aborted) break;
      const image = document.getElementById('videoFeed');
      const oldUrl = displayedUrl;
      image.src = nextUrl;
      image.style.display = 'block';
      displayedUrl = nextUrl;
      nextUrl = null;
      if (oldUrl) URL.revokeObjectURL(oldUrl);
      sequence = Number(response.headers.get('X-Frame-Sequence'));
      lastDisplayedAt = performance.now();
      browserFrames.push(lastDisplayedAt);
      browserFrames = browserFrames.filter(t => lastDisplayedAt - t < 2000);
    } catch (error) {
      if (!owner.signal.aborted) {
        document.getElementById('statusText').textContent = 'Đang chờ kết nối camera…';
        await waitPreview(250);
      }
    } finally {
      clearTimeout(timer);
      owner.signal.removeEventListener('abort', cancel);
      if (nextUrl) URL.revokeObjectURL(nextUrl);
    }
  }
}

function renderCameraState() {
  const button = document.getElementById('btnCamera');
  button.textContent = cameraActive ? '⏹️ Tắt camera' : '📹 Xem camera';
  button.classList.toggle('active', cameraActive);
  button.disabled = cameraBusy;
  document.getElementById('cameraPlaceholder').style.display = cameraActive ? 'none' : 'block';
  const detect = document.getElementById('btnDetect');
  detect.textContent = detectionActive ? '⏹️ Dừng Detect' : '🎯 Detect';
  detect.classList.toggle('active', detectionActive);
  detect.disabled = detectBusy || !cameraActive;
  if (!cameraActive) clearPreview();
}

async function cameraCommand(path) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 20000);
  try {
    const response = await fetch(path, {method: 'POST', signal: controller.signal});
    const text = await response.text();
    if (!response.ok) throw new Error(text);
  } finally {
    clearTimeout(timeout);
  }
}

async function toggleCamera() {
  if (cameraBusy) return;
  cameraBusy = true;
  const starting = !cameraActive;
  renderCameraState();
  document.getElementById('btnCamera').textContent = starting ? '⏳ Đang mở camera…' : '⏳ Đang tắt…';
  if (!starting) clearPreview();
  try {
    await cameraCommand(starting ? '/camera_start' : '/camera_stop');
    cameraActive = starting;
    if (!starting) detectionActive = false;
    if (starting) startPreviewLoop();
  } catch (error) {
    document.getElementById('statusText').textContent = 'Lỗi camera: ' + error.message;
  } finally {
    cameraBusy = false;
    renderCameraState();
    // Reconcile with the server even if the command response timed out.
    updateStats();
  }
}

async function toggleDetection() {
  if (!cameraActive || detectBusy) return;
  detectBusy = true;
  renderCameraState();
  try {
    await cameraCommand(detectionActive ? '/stop_detection' : '/start_detection');
  } catch (error) {
    document.getElementById('statusText').textContent = error.message;
  } finally {
    detectBusy = false;
    updateStats();
  }
}

let statsInFlight = false;
async function updateStats() {
  if (statsInFlight) return;
  statsInFlight = true;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 5000);
  try {
    const response = await fetch('/detection_stats', {cache: 'no-store', signal: controller.signal});
    if (!response.ok) throw new Error('Không đọc được trạng thái camera');
    const data = await response.json();
    if (!cameraBusy) {
      cameraActive = Boolean(data.camera_active);
      detectionActive = Boolean(data.detection_enabled);
      if (cameraActive && !previewController) startPreviewLoop();
      renderCameraState();
    }
    const now = performance.now();
    const recent = browserFrames.filter(t => now - t < 2000);
    const fps = recent.length > 1 && now - recent[recent.length - 1] < 1000
      ? (recent.length - 1) * 1000 / (recent[recent.length - 1] - recent[0]) : 0;
    document.getElementById('fpsText').textContent = fps.toFixed(1);
    document.getElementById('captureFps').textContent = data.capture_fps;
    document.getElementById('inferFps').textContent = data.inference_fps;
    document.getElementById('frameAge').textContent = data.frame_age_ms == null ? '—' : data.frame_age_ms + ' ms';
    document.getElementById('objectCount').textContent = data.plants_detected;
    document.getElementById('inferenceTime').textContent = data.inference_time + ' ms';
    document.getElementById('classificationPanel').style.display = data.plants_detected > 0 ? 'block' : 'none';
    document.getElementById('diseaseCount').textContent = data.disease_count;
    document.getElementById('healthyCount').textContent = data.healthy_count;
    document.getElementById('totalCount').textContent = data.plants_detected;
    let status = cameraActive ? (detectionActive ? 'Video trực tiếp + nhận diện' : 'Đang xem camera') : 'Camera đã tắt';
    if (detectionActive && data.result_age_ms != null) status += ' · Kết quả cách đây ' + Math.round(data.result_age_ms) + ' ms';
    if (data.camera_error) status = data.camera_error;
    if (cameraActive && lastDisplayedAt && now - lastDisplayedAt > 1500) {
      document.getElementById('videoFeed').style.display = 'none';
      status = 'Chưa có ảnh mới — đang kết nối lại…';
    }
    if (!cameraBusy) document.getElementById('statusText').textContent = status;
  } catch (error) {
    document.getElementById('statusText').textContent = 'Mất kết nối máy chủ';
    if (lastDisplayedAt && performance.now() - lastDisplayedAt > 1500) {
      document.getElementById('videoFeed').style.display = 'none';
      document.getElementById('fpsText').textContent = '0';
    }
  } finally {
    clearTimeout(timer);
    statsInFlight = false;
  }
}

async function startStatsUpdate() {
  if (statsRunning) return;
  statsRunning = true;
  const generation = ++statsGeneration;
  while (statsRunning && generation === statsGeneration) {
    await updateStats();
    await waitPreview(500);
  }
}

function goBack() {
  clearPreview();
  window.location.href = '/';
}

window.addEventListener('pagehide', () => {
  statsRunning = false;
  clearPreview();
  if (imageOptionInterval !== null) clearInterval(imageOptionInterval);
  // Leaving one viewer must not stop the camera for other viewers.
});
window.addEventListener('pageshow', () => startStatsUpdate());
startStatsUpdate();
