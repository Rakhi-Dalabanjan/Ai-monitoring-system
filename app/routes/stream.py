import logging
from flask import Blueprint, Response, jsonify, render_template, request
from app.models import Camera
from app.stream_manager import is_esp32_stream, validate_stream_url, stream_manager, AudioStreamWorker
import requests
import time
import cv2
import numpy as np
import threading
from collections import defaultdict

logger = logging.getLogger(__name__)
stream_bp = Blueprint('stream', __name__)

# Dictionary to keep audio workers per camera
audio_workers = {}

@stream_bp.route('/audio/<camera_id>')
def audio_stream(camera_id):
    """Stream audio from camera to browser"""
    camera = Camera.query.get_or_404(camera_id)
    stream_url = camera.get_stream_url()
    
    if camera_id not in audio_workers or not audio_workers[camera_id].is_alive():
        audio_workers[camera_id] = AudioStreamWorker(stream_url, camera_id)
        audio_workers[camera_id].start()

    def generate():
        while True:
            chunk = audio_workers[camera_id].get_audio_chunk()
            if chunk:
                yield chunk
            else:
                time.sleep(0.05)
    return Response(generate(), mimetype='audio/aac')

# Global frame cache for sharing streams between multiple clients
frame_cache = {}
stream_threads = {}
stream_locks = defaultdict(threading.Lock)

# Health check thread to restart dead stream threads
def stream_health_check(interval=60):
    def check():
        while True:
            try:
                # For each camera with a thread, check if alive
                for camera_id in list(stream_threads.keys()):
                    thread = stream_threads[camera_id]
                    # You may want to check if camera still exists in DB
                    camera = Camera.query.get(camera_id)
                    if camera and (not thread.is_alive()):
                        logger.warning(f"[HealthCheck] Restarting dead stream thread for camera {camera_id}")
                        stream_url = camera.get_stream_url() if hasattr(camera, 'get_stream_url') else camera.rtsp_url
                        start_stream_thread(camera_id, stream_url)
            except Exception as e:
                logger.error(f"[HealthCheck] Error: {e}")
            time.sleep(interval)
    t = threading.Thread(target=check, daemon=True)
    t.start()

# Start health check thread when module loads
stream_health_check()

def get_cached_frame(camera_id):
    """Get the latest frame from cache or None if not available"""
    return frame_cache.get(camera_id, {}).get('frame', None)

def update_frame_cache(camera_id, frame_bytes):
    """Update the frame cache with new frame data"""
    frame_cache[camera_id] = {
        'frame': frame_bytes,
        'timestamp': time.time()
    }

def start_stream_thread(camera_id, camera_url):
    """Start a background thread to continuously capture frames"""
    def capture_frames():
        logger.info(f"[Thread-{camera_id}] Starting capture thread for {camera_url}")
        
        try:
            if (camera_url.startswith('http://') or camera_url.startswith('https://') or 
                'mjpeg' in camera_url.lower() or ':81/' in camera_url):
                capture_frames_http(camera_id, camera_url)
            else:
                capture_frames_opencv(camera_id, camera_url)
        except Exception as e:
            logger.error(f"[Thread-{camera_id}] Error in capture thread: {e}")
            # Store error frame
            error_frame = generate_error_frame(f"Stream Error: {str(e)}")
            update_frame_cache(camera_id, error_frame)
    
    # Only start thread if not already running
    with stream_locks[camera_id]:
        if camera_id not in stream_threads or not stream_threads[camera_id].is_alive():
            thread = threading.Thread(target=capture_frames, daemon=True)
            thread.start()
            stream_threads[camera_id] = thread
            logger.info(f"[Thread-{camera_id}] Started new capture thread")

def capture_frames_http(camera_id, camera_url):
    """Capture frames from HTTP/MJPEG stream in background thread"""
    logger.info(f"[HTTP-{camera_id}] Starting HTTP capture: {camera_url}")
    
    headers = {
        'User-Agent': 'Mozilla/5.0 (compatible; StreamClient/1.0)',
        'Accept': 'multipart/x-mixed-replace,image/jpeg,*/*',
        'Connection': 'keep-alive'
    }
    
    while True:
        try:
            response = requests.get(camera_url, stream=True, headers=headers, timeout=10)
            response.raise_for_status()
            
            logger.info(f"[HTTP-{camera_id}] Connected successfully")
            
            buffer = b''
            frame_count = 0
            
            for chunk in response.iter_content(chunk_size=4096):
                if not chunk:
                    continue
                    
                buffer += chunk
                
                # Parse MJPEG frames
                while True:
                    start = buffer.find(b'\xff\xd8')  # JPEG start
                    end = buffer.find(b'\xff\xd9')    # JPEG end
                    
                    if start != -1 and end != -1 and end > start:
                        jpeg_frame = buffer[start:end+2]
                        buffer = buffer[end+2:]
                        
                        frame_count += 1
                        
                        # Validate and cache frame
                        if len(jpeg_frame) > 500:
                            update_frame_cache(camera_id, jpeg_frame)
                            
                            if frame_count % 100 == 0:
                                logger.info(f"[HTTP-{camera_id}] Cached {frame_count} frames")
                    else:
                        break
                        
                # Keep buffer manageable
                if len(buffer) > 100000:
                    buffer = buffer[-50000:]
                    
        except Exception as e:
            logger.error(f"[HTTP-{camera_id}] Error: {e}")
            error_frame = generate_error_frame(f"Connection Error: {str(e)}")
            update_frame_cache(camera_id, error_frame)
            time.sleep(5)  # Wait before retry

def capture_frames_opencv(camera_id, camera_url):
    """Capture frames using OpenCV in background thread"""
    logger.info(f"[OpenCV-{camera_id}] Starting OpenCV capture: {camera_url}")
    
    cap = None
    while True:
        try:
            # Try multiple OpenCV backends for better RTSP compatibility
            backends = [cv2.CAP_FFMPEG, cv2.CAP_ANY]
            
            for backend in backends:
                logger.info(f"[OpenCV-{camera_id}] Trying backend: {backend}")
                cap = cv2.VideoCapture(camera_url, backend)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                
                # Set additional properties for RTSP streams
                if camera_url.startswith('rtsp://'):
                    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'H264'))
                    
                if cap.isOpened():
                    logger.info(f"[OpenCV-{camera_id}] Successfully opened with backend {backend}")
                    break
                else:
                    if cap:
                        cap.release()
                    cap = None
            
            if not cap or not cap.isOpened():
                logger.error(f"[OpenCV-{camera_id}] Failed to open: {camera_url}")
                error_frame = generate_error_frame("Failed to connect to camera")
                update_frame_cache(camera_id, error_frame)
                time.sleep(10)  # Wait before retry
                continue
                
            logger.info(f"[OpenCV-{camera_id}] Stream opened successfully")
            
            frame_count = 0
            consecutive_failures = 0
            
            while True:
                ret, frame = cap.read()
                
                if not ret or frame is None:
                    consecutive_failures += 1
                    if consecutive_failures > 10:
                        logger.warning(f"[OpenCV-{camera_id}] Too many failures, reconnecting")
                        break
                    continue
                    
                consecutive_failures = 0
                frame_count += 1
                
                # Resize large frames
                height, width = frame.shape[:2]
                if width > 1280:
                    scale = 1280 / width
                    frame = cv2.resize(frame, (int(width * scale), int(height * scale)))
                
                # Encode and cache
                ret, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
                if ret:
                    frame_bytes = buffer.tobytes()
                    update_frame_cache(camera_id, frame_bytes)
                           
                    if frame_count % 100 == 0:
                        logger.info(f"[OpenCV-{camera_id}] Cached {frame_count} frames")
                
                time.sleep(0.033)  # ~30 FPS
                
        except Exception as e:
            logger.error(f"[OpenCV-{camera_id}] Error: {e}")
            error_frame = generate_error_frame(f"Camera Error: {str(e)}")
            update_frame_cache(camera_id, error_frame)
            time.sleep(10)  # Wait before retry
        finally:
            if cap:
                cap.release()

def generate_frames_from_cache(camera_id):
    """Generate frames from cache for multiple clients"""
    last_frame = None
    no_frame_count = 0
    
    while True:
        current_frame = get_cached_frame(camera_id)
        
        if current_frame:
            # Only send frame if it's different from last one
            if current_frame != last_frame:
                last_frame = current_frame
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' + current_frame + b'\r\n')
                no_frame_count = 0
            else:
                time.sleep(0.033)  # Small delay if same frame
        else:
            no_frame_count += 1
            # If no frame available for too long, send error frame
            if no_frame_count > 150:  # ~5 seconds at 30fps
                error_frame = generate_error_frame("Waiting for stream...")
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' + error_frame + b'\r\n')
                no_frame_count = 0
            time.sleep(0.033)

def generate_error_frame(message="Stream Unavailable"):
    """Generate a simple error frame as JPEG"""
    try:
        # Create error image - same size as your templates expect
        img = np.zeros((480, 640, 3), dtype=np.uint8)
        img[:] = (40, 40, 40)  # Dark gray background
        
        # Add text with proper positioning
        font = cv2.FONT_HERSHEY_SIMPLEX
        text_color = (0, 0, 255)  # Red
        white_color = (255, 255, 255)  # White
        gray_color = (200, 200, 200)  # Light gray
        
        # Main error title
        cv2.putText(img, "STREAM ERROR", (200, 180), font, 1.2, text_color, 3)
        
        # Error message (truncate if too long)
        if len(message) > 35:
            message = message[:32] + "..."
        cv2.putText(img, message, (80, 230), font, 0.7, white_color, 2)
        
        # Help text
        cv2.putText(img, "Check connection", (220, 280), font, 0.6, gray_color, 1)
        cv2.putText(img, "Reload page to retry", (200, 320), font, 0.6, gray_color, 1)
        
        # Encode as JPEG
        ret, buffer = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if ret:
            return buffer.tobytes()
        else:
            # Minimal fallback JPEG
            return b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00H\x00H\x00\x00\xff\xc0\x00\x11\x08\x01\xe0\x02\x80\x03\x01"\x00\x02\x11\x01\x03\x11\x01\xff\xc4\x00\x14\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x08\xff\xc4\x00\x14\x10\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\xff\xda\x00\x0c\x03\x01\x00\x02\x11\x03\x11\x00\x3f\x00\xaa\xff\xd9'
    except Exception as e:
        logger.error(f"Error generating error frame: {e}")
        # Return minimal valid JPEG if everything fails
        return b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00H\x00H\x00\x00\xff\xc0\x00\x11\x08\x01\xe0\x02\x80\x03\x01"\x00\x02\x11\x01\x03\x11\x01\xff\xc4\x00\x14\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x08\xff\xc4\x00\x14\x10\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\xff\xda\x00\x0c\x03\x01\x00\x02\x11\x03\x11\x00\x3f\x00\xaa\xff\xd9'

def generate_frames_http(camera_url):
    """Generate frames from HTTP/MJPEG stream"""
    logger.info(f"[HTTP] Starting HTTP stream: {camera_url}")
    
    headers = {
        'User-Agent': 'Mozilla/5.0 (compatible; StreamClient/1.0)',
        'Accept': 'multipart/x-mixed-replace,image/jpeg,*/*',
        'Connection': 'keep-alive'
    }
    
    try:
        # Connect with shorter timeout for faster failure detection
        response = requests.get(camera_url, stream=True, headers=headers, timeout=5)
        response.raise_for_status()
        
        logger.info(f"[HTTP] Connected successfully to {camera_url}")
        
        buffer = b''
        frame_count = 0
        
        for chunk in response.iter_content(chunk_size=4096):
            if not chunk:
                continue
                
            buffer += chunk
            
            # Parse MJPEG frames
            while True:
                start = buffer.find(b'\xff\xd8')  # JPEG start
                end = buffer.find(b'\xff\xd9')    # JPEG end
                
                if start != -1 and end != -1 and end > start:
                    jpeg_frame = buffer[start:end+2]
                    buffer = buffer[end+2:]
                    
                    frame_count += 1
                    
                    # Validate frame
                    if len(jpeg_frame) > 500:
                        yield (b'--frame\r\n'
                               b'Content-Type: image/jpeg\r\n\r\n' + jpeg_frame + b'\r\n')
                        
                        if frame_count % 50 == 0:
                            logger.info(f"[HTTP] Processed {frame_count} frames")
                else:
                    break
                    
            # Keep buffer manageable
            if len(buffer) > 100000:
                buffer = buffer[-50000:]
                
    except Exception as e:
        logger.error(f"[HTTP] Error: {e}")
        error_frame = generate_error_frame(f"Connection Error: {str(e)}")
        yield (b'--frame\r\n'
               b'Content-Type: image/jpeg\r\n\r\n' + error_frame + b'\r\n')

def generate_frames_opencv(camera_url):
    """Generate frames using OpenCV"""
    logger.info(f"[OpenCV] Starting stream: {camera_url}")
    
    # Add debug info for RTSP URLs
    if camera_url.startswith('rtsp://'):
        if '@' in camera_url:
            logger.info(f"[OpenCV] RTSP URL contains credentials")
        else:
            logger.warning(f"[OpenCV] RTSP URL missing credentials - this may cause 401 errors")
    
    cap = None
    try:
        # Try multiple OpenCV backends for better RTSP compatibility
        backends = [cv2.CAP_FFMPEG, cv2.CAP_ANY]
        
        for backend in backends:
            logger.info(f"[OpenCV] Trying backend: {backend}")
            cap = cv2.VideoCapture(camera_url, backend)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            
            # Set additional properties for RTSP streams
            if camera_url.startswith('rtsp://'):
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'H264'))
                
            if cap.isOpened():
                logger.info(f"[OpenCV] Successfully opened with backend {backend}")
                break
            else:
                logger.warning(f"[OpenCV] Backend {backend} failed")
                if cap:
                    cap.release()
                cap = None
        
        if not cap or not cap.isOpened():
            logger.error(f"[OpenCV] Failed to open: {camera_url}")
            error_frame = generate_error_frame("Failed to connect to camera")
            yield (b'--frame\r\n'
                   b'Content-Type: image/jpeg\r\n\r\n' + error_frame + b'\r\n')
            return
            
        logger.info(f"[OpenCV] Stream opened successfully")
        
        frame_count = 0
        consecutive_failures = 0
        
        while True:
            ret, frame = cap.read()
            
            if not ret or frame is None:
                consecutive_failures += 1
                if consecutive_failures > 5:
                    logger.warning(f"[OpenCV] Too many failures, stopping")
                    break
                continue
                
            consecutive_failures = 0
            frame_count += 1
            
            # Resize large frames
            height, width = frame.shape[:2]
            if width > 1280:
                scale = 1280 / width
                frame = cv2.resize(frame, (int(width * scale), int(height * scale)))
            
            # Encode
            ret, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if ret:
                frame_bytes = buffer.tobytes()
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n')
                       
                if frame_count % 50 == 0:
                    logger.info(f"[OpenCV] Processed {frame_count} frames")
            
            time.sleep(0.033)  # ~30 FPS
            
    except Exception as e:
        logger.error(f"[OpenCV] Error: {e}")
        error_frame = generate_error_frame(f"Camera Error: {str(e)}")
        yield (b'--frame\r\n'
               b'Content-Type: image/jpeg\r\n\r\n' + error_frame + b'\r\n')
    finally:
        if cap:
            cap.release()

def generate_frames(camera):
    """Main frame generator"""
    try:
        # Use get_stream_url() to build RTSP URL with username/password if present
        camera_url = camera.get_stream_url() if hasattr(camera, 'get_stream_url') else (
            camera.rtsp_url if hasattr(camera, 'rtsp_url') else str(camera)
        )
        
        if not camera_url:
            logger.error("Empty camera URL")
            error_frame = generate_error_frame("No camera URL configured")
            yield (b'--frame\r\n'
                   b'Content-Type: image/jpeg\r\n\r\n' + error_frame + b'\r\n')
            return
            
        logger.info(f"[Main] Processing camera: {camera_url}")
        
        # Route to appropriate handler
        if (camera_url.startswith('http://') or camera_url.startswith('https://') or 
            'mjpeg' in camera_url.lower() or ':81/' in camera_url):
            yield from generate_frames_http(camera_url)
        else:
            # For RTSP streams, try OpenCV first, then fallback to HTTP if needed
            try:
                yield from generate_frames_opencv(camera_url)
            except Exception as opencv_error:
                logger.warning(f"[Main] OpenCV failed: {opencv_error}")
                
                # If RTSP fails, try converting to HTTP (some cameras support both)
                if camera_url.startswith('rtsp://'):
                    # Try common HTTP alternatives
                    http_alternatives = []
                    
                    # Extract IP from RTSP URL
                    if '@' in camera_url:
                        # Has credentials: rtsp://user:pass@ip:port/path
                        cred_part, url_part = camera_url.split('@', 1)
                        credentials = cred_part.replace('rtsp://', '')
                        if ':' in url_part:
                            ip_port, path = url_part.split('/', 1)
                            ip = ip_port.split(':')[0]
                        else:
                            ip = url_part.split('/')[0]
                            
                        # Try HTTP with credentials
                        http_alternatives.extend([
                            f"http://{credentials}@{ip}/stream",
                            f"http://{credentials}@{ip}/mjpeg",
                            f"http://{credentials}@{ip}:8080/stream",
                        ])
                    
                    for http_url in http_alternatives:
                        logger.info(f"[Main] Trying HTTP fallback: {http_url}")
                        try:
                            yield from generate_frames_http(http_url)
                            return
                        except Exception as http_error:
                            logger.warning(f"[Main] HTTP fallback failed: {http_error}")
                            continue
                
                # If all else fails, re-raise the original error
                raise opencv_error
            
    except Exception as e:
        logger.error(f"[Main] Critical error: {e}")
        error_frame = generate_error_frame(f"System Error: {str(e)}")
        yield (b'--frame\r\n'
               b'Content-Type: image/jpeg\r\n\r\n' + error_frame + b'\r\n')

# Routes
@stream_bp.route('/video_feed/<int:camera_id>')
def video_feed(camera_id):
    """Video feed route with motion detection integration"""
    try:
        camera = Camera.query.get_or_404(camera_id)
        stream_url = camera.get_stream_url() if hasattr(camera, 'get_stream_url') else camera.rtsp_url
        logger.info(f"Video feed request for camera {camera_id}: {stream_url}")
        
        # Use stream manager for motion detection
        worker = stream_manager.get_or_start_stream(
            camera_id, 
            stream_url, 
            camera.stream_type if hasattr(camera, 'stream_type') else 'rtsp',
            {'motion_detection': True}  # Enable motion detection
        )
        
        def generate_frames_with_motion():
            while True:
                frame = worker.get_frame()
                if frame:
                    yield (b'--frame\r\n'
                           b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')
                else:
                    time.sleep(0.1)
        
        return Response(generate_frames_with_motion(),
                        mimetype='multipart/x-mixed-replace; boundary=frame')
        
    except Exception as e:
        logger.error(f"Error in video_feed for camera {camera_id}: {e}")
        # Fallback to original system
        camera = Camera.query.get_or_404(camera_id)
        stream_url = camera.get_stream_url() if hasattr(camera, 'get_stream_url') else camera.rtsp_url
        
        # Start capture thread if needed
        start_stream_thread(camera_id, stream_url)
        
        # Return cached frames
        return Response(generate_frames_from_cache(camera_id),
                        mimetype='multipart/x-mixed-replace; boundary=frame')

@stream_bp.route('/stream/<int:camera_id>')
def stream_feed(camera_id):
    """Stream route with shared streaming support"""
    try:
        camera = Camera.query.get_or_404(camera_id)
        # Get the actual stream URL with credentials if present
        stream_url = camera.get_stream_url() if hasattr(camera, 'get_stream_url') else camera.rtsp_url
        logger.info(f"Stream request for camera {camera_id}: {stream_url}")
        
        # Start capture thread if needed
        start_stream_thread(camera_id, stream_url)
        
        # Return cached frames
        return Response(generate_frames_from_cache(camera_id),
                        mimetype='multipart/x-mixed-replace; boundary=frame')
    except Exception as e:
        logger.error(f"Error in stream_feed for camera {camera_id}: {e}")
        error_frame = generate_error_frame(f"Camera {camera_id} not found")
        return Response((b'--frame\r\n'
                        b'Content-Type: image/jpeg\r\n\r\n' + error_frame + b'\r\n'),
                       mimetype='multipart/x-mixed-replace; boundary=frame')

# Test routes
@stream_bp.route('/test_esp32')
def test_esp32():
    """Test ESP32 camera"""
    test_url = "http://192.168.1.127:81/stream"
    logger.info(f"Testing ESP32: {test_url}")
    
    class TestCamera:
        def __init__(self, url):
            self.rtsp_url = url
    
    camera = TestCamera(test_url)
    return Response(generate_frames(camera),
                    mimetype='multipart/x-mixed-replace; boundary=frame')

@stream_bp.route('/test_sample')
def test_sample():
    """Test with a sample video"""
    # Use a more reliable test stream
    test_url = "https://sample-videos.com/zip/10/mp4/SampleVideo_1280x720_1mb.mp4"
    logger.info(f"Testing sample video: {test_url}")
    
    class TestCamera:
        def __init__(self, url):
            self.rtsp_url = url
    
    camera = TestCamera(test_url)
    return Response(generate_frames(camera),
                    mimetype='multipart/x-mixed-replace; boundary=frame')

@stream_bp.route('/test_page')
def test_page():
    """Test page with embedded streams"""
    return '''
    <!DOCTYPE html>
    <html>
    <head>
        <title>Stream Test</title>
        <style>
            body { font-family: Arial, sans-serif; margin: 20px; background: #f5f5f5; }
            .container { max-width: 1200px; margin: 0 auto; }
            .stream-container { 
                margin: 20px 0; 
                padding: 20px; 
                border: 1px solid #ddd; 
                background: white;
                border-radius: 8px;
                box-shadow: 0 2px 4px rgba(0,0,0,0.1);
            }
            .stream-container h2 { 
                margin-top: 0; 
                color: #333;
                border-bottom: 2px solid #007bff;
                padding-bottom: 10px;
            }
            img { 
                max-width: 100%; 
                height: auto; 
                border: 2px solid #ddd; 
                border-radius: 4px;
                display: block;
                margin: 10px 0;
            }
            .status { 
                padding: 10px; 
                border-radius: 4px; 
                margin: 10px 0;
                font-weight: bold;
            }
            .error { color: #dc3545; background: #f8d7da; border: 1px solid #f5c6cb; }
            .success { color: #155724; background: #d4edda; border: 1px solid #c3e6cb; }
            .info { color: #0c5460; background: #d1ecf1; border: 1px solid #bee5eb; }
            .url { 
                background: #f8f9fa; 
                padding: 8px; 
                border-radius: 4px; 
                font-family: monospace; 
                border-left: 4px solid #007bff;
                margin: 10px 0;
            }
        </style>
    </head>
    <body>
        <div class="container">
            <h1>🎥 Stream Test Dashboard</h1>
            <div class="status info">Testing camera streams and connectivity</div>
            
            <div class="stream-container">
                <h2>📷 ESP32 Camera Test</h2>
                <div class="url">URL: http://192.168.1.127:81/stream</div>
                <img src="/test_esp32" alt="ESP32 Stream" 
                     onerror="this.style.border='2px solid red'; this.alt='❌ ESP32 Stream Failed';">
                <div class="status" id="esp32-status">Loading ESP32 stream...</div>
            </div>
            
            <div class="stream-container">
                <h2>🎬 Sample Video Test</h2>
                <div class="url">URL: Sample video stream for testing</div>
                <img src="/test_sample" alt="Sample Video Stream"
                     onerror="this.style.border='2px solid red'; this.alt='❌ Sample Video Failed';">
                <div class="status" id="sample-status">Loading sample video...</div>
            </div>
        </div>
        
        <script>
            // Status checking
            function checkStreamStatus() {
                const esp32Img = document.querySelector('img[src="/test_esp32"]');
                const sampleImg = document.querySelector('img[src="/test_sample"]');
                const esp32Status = document.getElementById('esp32-status');
                const sampleStatus = document.getElementById('sample-status');
                
                // Check if images loaded
                setTimeout(() => {
                    if (esp32Img.complete && esp32Img.naturalWidth > 0) {
                        esp32Status.textContent = '✅ ESP32 stream working!';
                        esp32Status.className = 'status success';
                    } else {
                        esp32Status.textContent = '❌ ESP32 stream failed - check camera connection';
                        esp32Status.className = 'status error';
                    }
                    
                    if (sampleImg.complete && sampleImg.naturalWidth > 0) {
                        sampleStatus.textContent = '✅ Sample video working!';
                        sampleStatus.className = 'status success';
                    } else {
                        sampleStatus.textContent = '❌ Sample video failed - check internet connection';
                        sampleStatus.className = 'status error';
                    }
                }, 3000);
            }
            
            // Run status check
            checkStreamStatus();
            
            // Auto refresh every 30 seconds
            setInterval(() => {
                location.reload();
            }, 30000);
        </script>
    </body>
    </html>
    '''

@stream_bp.route('/debug_camera/<int:camera_id>')
def debug_camera(camera_id):
    """Debug camera configuration"""
    try:
        camera = Camera.query.get_or_404(camera_id)
        
        debug_info = {
            "camera_id": camera.id,
            "name": camera.name,
            "rtsp_url": camera.rtsp_url,
            "username": camera.username,
            "password": camera.password,
            "stream_type": camera.stream_type,
            "generated_url": camera.get_stream_url() if hasattr(camera, 'get_stream_url') else "Method not available"
        }
        
        return jsonify(debug_info)
    except Exception as e:
        return jsonify({"error": str(e)})

@stream_bp.route('/status')
def status():
    """Stream service status"""
    return jsonify({
        "status": "active",
        "service": "Land Monitoring Stream Service",
        "version": "2.0",
        "message": "Stream service is running",
        "routes": {
            "camera_streams": [
                "/video_feed/<camera_id>",
                "/stream/<camera_id>"
            ],
            "test_streams": [
                "/test_esp32",
                "/test_sample", 
                "/test_page"
            ],
            "motion_detection": [
                "/motion_status/<camera_id>",
                "/toggle_motion/<camera_id>",
                "/set_motion_threshold/<camera_id>"
            ],
            "status": "/status"
        }
    })

@stream_bp.route('/motion_status/<int:camera_id>')
def motion_status(camera_id):
    """Get motion detection status for a camera"""
    try:
        status = stream_manager.get_motion_status(camera_id)
        return jsonify({
            "camera_id": camera_id,
            "motion_status": status,
            "timestamp": time.time()
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@stream_bp.route('/toggle_motion/<int:camera_id>')
def toggle_motion(camera_id):
    """Toggle motion detection for a camera"""
    try:
        enable = request.args.get('enable')
        if enable is not None:
            enable = enable.lower() in ['true', '1', 'yes', 'on']
        
        result = stream_manager.toggle_motion_detection(camera_id, enable)
        return jsonify({
            "camera_id": camera_id,
            "motion_detection_enabled": result,
            "message": f"Motion detection {'enabled' if result else 'disabled'} for camera {camera_id}"
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@stream_bp.route('/set_motion_threshold/<int:camera_id>')
def set_motion_threshold(camera_id):
    """Set motion detection threshold for a camera"""
    try:
        threshold = request.args.get('threshold', type=int)
        if threshold is None or threshold < 0:
            return jsonify({"error": "Invalid threshold value"}), 400
        
        success = stream_manager.set_motion_threshold(camera_id, threshold)
        if success:
            return jsonify({
                "camera_id": camera_id,
                "new_threshold": threshold,
                "message": f"Motion threshold set to {threshold} for camera {camera_id}"
            })
        else:
            return jsonify({"error": "Failed to set motion threshold"}), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@stream_bp.route('/set_motion_sensitivity/<int:camera_id>')
def set_motion_sensitivity(camera_id):
    """Set motion detection sensitivity for a camera"""
    try:
        sensitivity = request.args.get('sensitivity', 'medium')
        if sensitivity not in ['high', 'medium', 'low']:
            return jsonify({"error": "Invalid sensitivity value. Use: high, medium, or low"}), 400
        
        success = stream_manager.set_motion_sensitivity(camera_id, sensitivity)
        if success:
            return jsonify({
                "camera_id": camera_id,
                "new_sensitivity": sensitivity,
                "message": f"Motion sensitivity set to {sensitivity} for camera {camera_id}"
            })
        else:
            return jsonify({"error": "Failed to set motion sensitivity"}), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@stream_bp.route('/get_motion_alerts/<int:camera_id>')
def get_motion_alerts_for_camera(camera_id):
    """Get motion alerts for a specific camera"""
    try:
        limit = request.args.get('limit', 50, type=int)
        alerts = stream_manager.get_motion_alerts(camera_id, limit)
        
        formatted_alerts = []
        for alert in alerts:
            formatted_alerts.append({
                'timestamp': alert['timestamp'],
                'areas_count': len(alert.get('areas', [])),
                'total_area': alert.get('total_area', 0),
                'duration': alert.get('duration', 0),
                'detection_type': alert.get('detection_type', 'unknown'),
                'far_motion': alert.get('far_motion', False),
                'snapshot': alert.get('snapshot')
            })
        
        return jsonify({
            "camera_id": camera_id,
            "alerts": formatted_alerts,
            "total_count": len(formatted_alerts)
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@stream_bp.route('/motion_alerts/<int:camera_id>')
def motion_alerts(camera_id):
    """Get recent motion alerts for a camera"""
    try:
        status = stream_manager.get_motion_status(camera_id)
        if 'error' not in status:
            stream = stream_manager.streams.get(camera_id)
            if stream:
                significant_events = [
                    {
                        'timestamp': event['timestamp'],
                        'areas': len(event['areas']),
                        'total_area': event['total_area'],
                        'duration': event.get('duration', 0),
                        'snapshot': event.get('snapshot'),
                        'time_ago': time.time() - event['timestamp']
                    }
                    for event in stream.motion_events 
                    if event.get('significant', False)
                ]
                
                return jsonify({
                    "camera_id": camera_id,
                    "alerts": significant_events[-10:],  # Last 10 alerts
                    "total_alerts": len(significant_events),
                    "current_status": status,
                    "timestamp": time.time()
                })
        
        return jsonify({"error": "Camera not found or not active"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@stream_bp.route('/motion_snapshot/<filename>')
def motion_snapshot(filename):
    """Serve motion detection snapshots"""
    try:
        from flask import send_from_directory
        return send_from_directory('static/motion_snapshots', filename)
    except FileNotFoundError:
        return jsonify({"error": "Snapshot not found"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@stream_bp.route('/motion_demo')
def motion_demo():
    """Motion detection demonstration page"""
    return render_template('motion_demo.html')

@stream_bp.route('/motion_config')
def motion_config():
    """Motion detection configuration page"""
    from flask_login import current_user
    from ..models import Camera
    
    if current_user.is_admin:
        cameras = Camera.query.all()
    else:
        cameras = []
        for section in current_user.sections:
            cameras.extend(section.cameras)
    
    return render_template('client/motion_config.html', cameras=cameras)

@stream_bp.route('/motion_alerts_data')
def motion_alerts_data():
    """API endpoint to get motion alerts data with filtering and pagination"""
    try:
        from flask_login import current_user
        from datetime import datetime, timedelta
        import time
        
        # Get query parameters
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        camera_id = request.args.get('camera_id', type=int)
        time_filter = request.args.get('time_filter', 'today')
        
        # Calculate time filter
        now = time.time()
        if time_filter == 'today':
            start_time = now - 86400  # 24 hours
        elif time_filter == 'week':
            start_time = now - 604800  # 7 days
        elif time_filter == 'month':
            start_time = now - 2592000  # 30 days
        else:  # all
            start_time = 0
        
        # Collect alerts from all cameras
        all_alerts = []
        camera_alerts_count = {}
        
        # Get cameras user has access to
        if current_user.is_admin:
            from ..models import Camera
            accessible_cameras = Camera.query.all()
        else:
            accessible_cameras = []
            for section in current_user.sections:
                accessible_cameras.extend(section.cameras)
        
        accessible_camera_ids = [cam.id for cam in accessible_cameras]
        
        for cam_id in accessible_camera_ids:
            if camera_id and cam_id != camera_id:
                continue
                
            stream = stream_manager.streams.get(cam_id)
            if stream:
                # Get motion events from stream
                camera_events = [
                    event for event in stream.motion_events 
                    if event['timestamp'] >= start_time and event.get('significant', False)
                ]
                
                camera_alerts_count[cam_id] = len(camera_events)
                
                # Add camera info to events
                camera_name = next((cam.name for cam in accessible_cameras if cam.id == cam_id), f"Camera {cam_id}")
                for event in camera_events:
                    event['camera_id'] = cam_id
                    event['camera_name'] = camera_name
                
                all_alerts.extend(camera_events)
        
        # Sort alerts by timestamp (newest first)
        all_alerts.sort(key=lambda x: x['timestamp'], reverse=True)
        
        # Calculate statistics
        today_start = now - 86400
        week_start = now - 604800
        
        today_alerts = len([a for a in all_alerts if a['timestamp'] >= today_start])
        week_alerts = len([a for a in all_alerts if a['timestamp'] >= week_start])
        total_alerts = len(all_alerts)
        
        # Find most active camera
        most_active_camera = None
        if camera_alerts_count:
            most_active_id = max(camera_alerts_count, key=camera_alerts_count.get)
            most_active_camera = next((cam.name for cam in accessible_cameras if cam.id == most_active_id), f"Camera {most_active_id}")
        
        # Pagination
        total_pages = (len(all_alerts) - 1) // per_page + 1 if all_alerts else 1
        start_idx = (page - 1) * per_page
        end_idx = start_idx + per_page
        page_alerts = all_alerts[start_idx:end_idx]
        
        # Format alerts for response
        formatted_alerts = []
        for alert in page_alerts:
            formatted_alerts.append({
                'camera_id': alert['camera_id'],
                'camera_name': alert['camera_name'],
                'timestamp': alert['timestamp'],
                'motion_areas': len(alert.get('areas', [])),
                'total_area': alert.get('total_area', 0),
                'duration': alert.get('duration', 0),
                'snapshot': alert.get('snapshot')
            })
        
        return jsonify({
            'alerts': formatted_alerts,
            'statistics': {
                'today': today_alerts,
                'week': week_alerts,
                'total': total_alerts,
                'most_active_camera': most_active_camera
            },
            'pagination': {
                'current_page': page,
                'total_pages': total_pages,
                'per_page': per_page,
                'total_items': len(all_alerts)
            }
        })
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@stream_bp.route('/clear_motion_data', methods=['POST'])
def clear_motion_data():
    """Clear all motion detection data and snapshots"""
    try:
        from flask_login import current_user
        import os
        import shutil
        
        if not current_user.is_authenticated:
            return jsonify({"error": "Authentication required"}), 401
        
        # Clear motion events from all streams
        cleared_cameras = []
        for camera_id, stream in stream_manager.streams.items():
            if stream:
                event_count = len(stream.motion_events)
                stream.motion_events = []  # Clear motion events
                stream.last_significant_motion = 0  # Reset last motion time
                cleared_cameras.append({
                    'camera_id': camera_id,
                    'cleared_events': event_count
                })
        
        # Clear motion snapshots folder
        snapshots_dir = os.path.join('app', 'static', 'motion_snapshots')
        deleted_files = 0
        if os.path.exists(snapshots_dir):
            for filename in os.listdir(snapshots_dir):
                if filename.endswith(('.jpg', '.jpeg', '.png')):
                    file_path = os.path.join(snapshots_dir, filename)
                    try:
                        os.remove(file_path)
                        deleted_files += 1
                    except Exception as e:
                        logger.warning(f"Could not delete snapshot {filename}: {e}")
        
        logger.info(f"Motion data cleared by user {current_user.username}: "
                   f"{len(cleared_cameras)} cameras, {deleted_files} snapshots deleted")
        
        return jsonify({
            "message": "Motion detection data cleared successfully",
            "cleared_cameras": cleared_cameras,
            "deleted_snapshots": deleted_files,
            "total_cameras_cleared": len(cleared_cameras)
        })
        
    except Exception as e:
        logger.error(f"Error clearing motion data: {e}")
        return jsonify({"error": str(e)}), 500

@stream_bp.route('/delete_motion_alert', methods=['POST'])
def delete_motion_alert():
    """Delete a specific motion alert"""
    try:
        from flask_login import current_user
        import os
        
        if not current_user.is_authenticated:
            return jsonify({"error": "Authentication required"}), 401
        
        data = request.get_json()
        camera_id = data.get('camera_id')
        timestamp = data.get('timestamp')
        
        if not camera_id or not timestamp:
            return jsonify({"error": "Camera ID and timestamp required"}), 400
        
        # Find and remove the specific motion event
        stream = stream_manager.streams.get(camera_id)
        if not stream:
            return jsonify({"error": "Camera not found"}), 404
        
        # Find the event by timestamp
        event_to_delete = None
        for i, event in enumerate(stream.motion_events):
            if abs(event['timestamp'] - timestamp) < 1.0:  # Within 1 second tolerance
                event_to_delete = event
                break
        
        if not event_to_delete:
            return jsonify({"error": "Motion alert not found"}), 404
        
        # Delete the snapshot file if it exists
        snapshot_deleted = False
        if 'snapshot' in event_to_delete and event_to_delete['snapshot']:
            snapshot_path = os.path.join('app', 'static', 'motion_snapshots', event_to_delete['snapshot'])
            if os.path.exists(snapshot_path):
                try:
                    os.remove(snapshot_path)
                    snapshot_deleted = True
                    logger.info(f"Deleted snapshot: {event_to_delete['snapshot']}")
                except Exception as e:
                    logger.warning(f"Could not delete snapshot {event_to_delete['snapshot']}: {e}")
        
        # Remove the event from the list
        stream.motion_events.remove(event_to_delete)
        
        logger.info(f"Motion alert deleted by user {current_user.username}: "
                   f"Camera {camera_id}, timestamp {timestamp}")
        
        return jsonify({
            "message": "Motion alert deleted successfully",
            "camera_id": camera_id,
            "timestamp": timestamp,
            "snapshot_deleted": snapshot_deleted
        })
        
    except Exception as e:
        logger.error(f"Error deleting motion alert: {e}")
        return jsonify({"error": str(e)}), 500

@stream_bp.route('/add_test_motion_alert', methods=['POST'])
def add_test_motion_alert():
    """Add a test motion alert for debugging"""
    try:
        from flask_login import current_user
        import time
        
        if not current_user.is_authenticated:
            return jsonify({"error": "Authentication required"}), 401
        
        data = request.get_json()
        camera_id = data.get('camera_id', 1)  # Default to camera 1
        
        # Get or create stream
        stream = stream_manager.streams.get(camera_id)
        if not stream:
            return jsonify({"error": "Camera not found"}), 404
        
        # Create test motion event
        test_event = {
            'timestamp': time.time(),
            'motion_areas': 2,
            'total_area': 1250,
            'duration': 3.5,
            'significant': True,
            'areas': [
                {'x': 100, 'y': 50, 'width': 80, 'height': 60},
                {'x': 300, 'y': 200, 'width': 100, 'height': 90}
            ]
        }
        
        # Add to motion events
        stream.motion_events.append(test_event)
        
        # Keep only last 100 events
        if len(stream.motion_events) > 100:
            stream.motion_events = stream.motion_events[-100:]
        
        logger.info(f"Test motion alert added for camera {camera_id}")
        
        return jsonify({
            "message": "Test motion alert added successfully",
            "camera_id": camera_id,
            "timestamp": test_event['timestamp']
        })
        
    except Exception as e:
        logger.error(f"Error adding test motion alert: {e}")
        return jsonify({"error": str(e)}), 500
