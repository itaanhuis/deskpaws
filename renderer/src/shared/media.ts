/** Image helpers: downscale user images / webcam frames to JPEG base64 for the vision model. */

export async function fileToJpegBase64(file: Blob, maxSide = 1280, quality = 0.85): Promise<string> {
  const bitmap = await createImageBitmap(file);
  try {
    return bitmapToJpegBase64(bitmap, maxSide, quality);
  } finally {
    bitmap.close();
  }
}

export function bitmapToJpegBase64(source: CanvasImageSource & { width: number; height: number }, maxSide = 1280, quality = 0.85): string {
  const scale = Math.min(1, maxSide / Math.max(source.width, source.height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(source.width * scale));
  canvas.height = Math.max(1, Math.round(source.height * scale));
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('Canvas not available');
  ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL('image/jpeg', quality).split(',')[1];
}

/** Take one webcam photo (fallback when the backend has no OpenCV). */
export async function captureWebcamDataUrl(): Promise<string> {
  const stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false });
  try {
    const video = document.createElement('video');
    video.muted = true;
    video.playsInline = true;
    video.srcObject = stream;
    await video.play();
    await new Promise((r) => setTimeout(r, 700)); // let exposure settle
    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth || 1280;
    canvas.height = video.videoHeight || 720;
    canvas.getContext('2d')!.drawImage(video, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg', 0.88);
  } finally {
    stream.getTracks().forEach((t) => t.stop());
  }
}
