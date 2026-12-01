"""
Advanced Browser fingerprint management for anti-detection and device ban prevention.

Provides unique fingerprints per browser with comprehensive anti-fingerprinting:
- User agents with realistic version distributions
- Screen resolutions and viewports
- Canvas fingerprinting protection with per-session noise
- WebGL fingerprinting protection with realistic GPU parameters
- AudioContext fingerprinting protection
- Font enumeration randomization
- WebRTC IP leak prevention
- Navigator properties spoofing
- Client hints (Sec-CH-UA) completeness
- Battery API simulation
- Media devices enumeration
- Permissions API simulation
- Timezone/locale correlation with proxy
- Hardware identifiers (CPU, RAM, GPU)
"""

from __future__ import annotations

import random
import hashlib
import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any, Tuple
from enum import Enum


class BrowserType(Enum):
    CHROME = "chrome"
    CHROMIUM = "chromium"
    EDGE = "edge"
    BRAVE = "brave"
    OPERA = "opera"
    FIREFOX = "firefox"


class OSType(Enum):
    WINDOWS = "windows"
    MACOS = "macos"
    LINUX = "linux"


# Realistic GPU databases by vendor
GPU_DATABASE = {
    "NVIDIA": {
        "windows": [
            "NVIDIA GeForce RTX 4090",
            "NVIDIA GeForce RTX 4080",
            "NVIDIA GeForce RTX 4070 Ti",
            "NVIDIA GeForce RTX 4070",
            "NVIDIA GeForce RTX 3090 Ti",
            "NVIDIA GeForce RTX 3090",
            "NVIDIA GeForce RTX 3080 Ti",
            "NVIDIA GeForce RTX 3080",
            "NVIDIA GeForce RTX 3070 Ti",
            "NVIDIA GeForce RTX 3070",
            "NVIDIA GeForce RTX 3060 Ti",
            "NVIDIA GeForce RTX 3060",
            "NVIDIA GeForce GTX 1660 Super",
            "NVIDIA GeForce GTX 1660",
            "NVIDIA GeForce GTX 1650 Super",
            "NVIDIA GeForce GTX 1650",
            "NVIDIA GeForce RTX 2080 Ti",
            "NVIDIA GeForce RTX 2080",
            "NVIDIA GeForce RTX 2070 Super",
            "NVIDIA GeForce RTX 2070",
            "NVIDIA GeForce RTX 2060 Super",
            "NVIDIA GeForce RTX 2060",
            "NVIDIA GeForce GTX 1080 Ti",
            "NVIDIA GeForce GTX 1080",
            "NVIDIA GeForce GTX 1070 Ti",
            "NVIDIA GeForce GTX 1070",
            "NVIDIA GeForce GTX 1060 6GB",
            "NVIDIA GeForce GTX 1060 3GB",
            "NVIDIA GeForce GTX 1050 Ti",
            "NVIDIA GeForce GTX 1050",
        ],
        "macos": [
            "NVIDIA GeForce GTX 680MX",
            "NVIDIA GeForce GTX 780M",
            "NVIDIA GeForce GTX 675MX",
        ],
        "linux": [
            "NVIDIA GeForce RTX 3080",
            "NVIDIA GeForce RTX 3070",
            "NVIDIA GeForce RTX 3060",
            "NVIDIA GeForce RTX 2080",
            "NVIDIA GeForce RTX 2070",
            "NVIDIA GeForce GTX 1660",
            "NVIDIA GeForce GTX 1080",
            "NVIDIA GeForce GTX 1070",
            "NVIDIA GeForce GTX 1060",
            "NVIDIA GeForce GTX 1050 Ti",
        ],
    },
    "AMD": {
        "windows": [
            "AMD Radeon RX 7900 XTX",
            "AMD Radeon RX 7900 XT",
            "AMD Radeon RX 7800 XT",
            "AMD Radeon RX 7700 XT",
            "AMD Radeon RX 6950 XT",
            "AMD Radeon RX 6900 XT",
            "AMD Radeon RX 6800 XT",
            "AMD Radeon RX 6800",
            "AMD Radeon RX 6750 XT",
            "AMD Radeon RX 6700 XT",
            "AMD Radeon RX 6650 XT",
            "AMD Radeon RX 6600 XT",
            "AMD Radeon RX 6600",
            "AMD Radeon RX 5700 XT",
            "AMD Radeon RX 5700",
            "AMD Radeon RX 5600 XT",
            "AMD Radeon RX 5600",
            "AMD Radeon RX 5500 XT",
            "AMD Radeon RX 580",
            "AMD Radeon RX 570",
            "AMD Radeon RX 560",
        ],
        "macos": [
            "AMD Radeon Pro 5600M",
            "AMD Radeon Pro 5500M",
            "AMD Radeon Pro Vega 64X",
            "AMD Radeon Pro Vega 56",
            "AMD Radeon Pro 580X",
            "AMD Radeon Pro 570X",
            "AMD Radeon Pro 560X",
        ],
        "linux": [
            "AMD Radeon RX 6800 XT",
            "AMD Radeon RX 6700 XT",
            "AMD Radeon RX 5700 XT",
            "AMD Radeon RX 580",
            "AMD Radeon RX 570",
        ],
    },
    "Intel": {
        "windows": [
            "Intel(R) UHD Graphics 770",
            "Intel(R) UHD Graphics 730",
            "Intel(R) UHD Graphics 630",
            "Intel(R) Iris Xe Graphics",
            "Intel(R) Iris Xe MAX Graphics",
            "Intel(R) UHD Graphics 620",
            "Intel(R) HD Graphics 630",
            "Intel(R) HD Graphics 530",
        ],
        "macos": [
            "Intel Iris Plus Graphics 655",
            "Intel Iris Plus Graphics 645",
            "Intel Iris Graphics 6100",
            "Intel HD Graphics 6000",
        ],
        "linux": [
            "Intel(R) UHD Graphics 630",
            "Intel(R) Iris Xe Graphics",
            "Intel(R) HD Graphics 620",
            "Intel(R) HD Graphics 520",
        ],
    },
    "Apple": {
        "macos": [
            "Apple M1",
            "Apple M1 Pro",
            "Apple M1 Max",
            "Apple M1 Ultra",
            "Apple M2",
            "Apple M2 Pro",
            "Apple M2 Max",
            "Apple M2 Ultra",
            "Apple M3",
            "Apple M3 Pro",
            "Apple M3 Max",
        ],
    },
}


@dataclass
class FingerprintConfig:
    """Complete browser fingerprint configuration."""
    
    # Browser identity
    browser_type: BrowserType = BrowserType.CHROME
    browser_version: str = "131.0.0.0"
    user_agent: str = ""
    browser_build_id: str = ""
    
    # OS identity
    os_type: OSType = OSType.WINDOWS
    os_version: str = "10.0.19045"
    platform: str = "Win32"
    os_build: str = ""
    
    # Screen
    screen_width: int = 1920
    screen_height: int = 1080
    screen_color_depth: int = 24
    screen_pixel_ratio: float = 1.0
    viewport_width: int = 1280
    viewport_height: int = 720
    screen_orientation: str = "landscape-primary"
    screen_avail_width: int = 1920
    screen_avail_height: int = 1040  # minus taskbar
    
    # Hardware
    hardware_concurrency: int = 8
    device_memory: int = 8
    max_touch_points: int = 0
    cpu_architecture: str = "x86_64"
    cpu_cores_physical: int = 4
    cpu_cores_logical: int = 8
    cpu_brand: str = "Intel(R) Core(TM) i7-10700 CPU @ 2.90GHz"
    
    # GPU
    gpu_vendor: str = "NVIDIA"
    gpu_renderer: str = "NVIDIA GeForce RTX 3080"
    gpu_driver_version: str = "31.0.15.2849"
    gpu_vram: int = 10240  # MB
    
    # Locale & Timezone
    language: str = "ru-RU"
    languages: List[str] = field(default_factory=lambda: ["ru-RU", "ru", "en-US", "en"])
    timezone: str = "Europe/Moscow"
    timezone_offset: int = -180  # UTC+3 in minutes
    region: str = "RU"
    
    # WebGL
    webgl_vendor: str = "Google Inc. (NVIDIA)"
    webgl_renderer: str = "ANGLE (NVIDIA, NVIDIA GeForce RTX 3080 Direct3D11 vs_5_0 ps_5_0, D3D11)"
    webgl_version: str = "WebGL 1.0 (OpenGL ES 2.0 Chromium)"
    webgl2_version: str = "WebGL 2.0 (OpenGL ES 3.0 Chromium)"
    webgl_shading_language_version: str = "WebGL GLSL ES 1.00"
    webgl2_shading_language_version: str = "WebGL GLSL ES 3.00"
    webgl_max_texture_size: int = 16384
    webgl_max_vertex_attribs: int = 16
    webgl_max_vertex_uniform_vectors: int = 256
    webgl_max_fragment_uniform_vectors: int = 221
    webgl_max_varying_vectors: int = 15
    webgl_max_texture_image_units: int = 16
    webgl_max_combined_texture_image_units: int = 32
    webgl_max_cube_map_texture_size: int = 16384
    webgl_max_renderbuffer_size: int = 16384
    webgl_max_viewport_dims: Tuple[int, int] = (16384, 16384)
    webgl_aliased_line_width_range: Tuple[float, float] = (1.0, 1.0)
    webgl_aliased_point_size_range: Tuple[float, float] = (1.0, 1023.0)
    webgl_depth_bits: int = 24
    webgl_stencil_bits: int = 8
    webgl_alpha_bits: int = 8
    webgl_red_bits: int = 8
    webgl_green_bits: int = 8
    webgl_blue_bits: int = 8
    
    # Canvas
    canvas_noise: float = 0.001
    canvas_noise_seed: int = 0
    canvas_font_fingerprint: str = ""
    
    # Audio
    audio_context_fingerprint: float = 0.0001
    audio_sample_rate: float = 48000.0
    audio_channel_count: int = 2
    audio_output_latency: float = 0.01
    
    # Permissions
    permissions: Dict[str, str] = field(default_factory=lambda: {
        "geolocation": "denied",
        "notifications": "denied",
        "camera": "denied",
        "microphone": "prompt",
        "push": "denied",
        "midi": "denied",
        "midi-sysex": "denied",
        "background-sync": "denied",
        "periodic-background-sync": "denied",
        "persistent-storage": "granted",
        "ambient-light-sensor": "denied",
        "accelerometer": "denied",
        "gyroscope": "denied",
        "magnetometer": "denied",
        "payment-handler": "denied",
    })
    
    # Plugins & Extensions
    plugins: List[Dict[str, Any]] = field(default_factory=list)
    mime_types: List[Dict[str, Any]] = field(default_factory=list)
    
    # Battery
    battery_charging: bool = True
    battery_level: float = 1.0
    battery_charging_time: float = 0.0
    battery_discharging_time: float = float('inf')
    
    # Connection
    connection_type: str = "ethernet"
    connection_downlink: float = 10.0
    connection_downlink_max: float = 100.0
    connection_rtt: int = 50
    connection_effective_type: str = "4g"
    connection_save_data: bool = False
    
    # WebRTC
    webrtc_ice_servers: List[Dict[str, Any]] = field(default_factory=list)
    webrtc_ip_handling: str = "disable_non_proxied_udp"
    webrtc_prevent_leak: bool = True
    
    # Fonts (randomized per fingerprint)
    fonts: List[str] = field(default_factory=list)
    font_fingerprint_hash: str = ""
    
    # Media devices
    media_devices: List[Dict[str, Any]] = field(default_factory=list)
    
    # Client hints (Sec-CH-UA)
    client_hints: Dict[str, str] = field(default_factory=dict)
    
    # Storage
    local_storage_enabled: bool = True
    session_storage_enabled: bool = True
    indexed_db_enabled: bool = True
    cookie_store_enabled: bool = True
    
    # Cookies
    cookies_enabled: bool = True
    third_party_cookies: str = "blocked"
    
    # Do Not Track
    do_not_track: Optional[str] = "1"
    
    # Privacy features
    reduced_motion: str = "no-preference"
    forced_colors: str = "none"
    color_scheme: str = "light"
    prefers_contrast: str = "no-preference"
    
    # Performance timing
    performance_timing_offset: int = 0
    
    # Sensor APIs
    device_orientation: Optional[Dict] = None
    device_motion: Optional[Dict] = None
    
    def __post_init__(self):
        if not self.user_agent:
            self.user_agent = self._generate_user_agent()
        if not self.plugins:
            self.plugins = self._generate_plugins()
        if not self.mime_types:
            self.mime_types = self._generate_mime_types()
        if not self.media_devices:
            self.media_devices = self._generate_media_devices()
        if not self.client_hints:
            self.client_hints = self._generate_client_hints()
        if not self.fonts:
            self.fonts = self._generate_fonts()
        if not self.canvas_font_fingerprint:
            self.canvas_font_fingerprint = hashlib.md5("".join(self.fonts).encode()).hexdigest()[:16]
        if not self.font_fingerprint_hash:
            self.font_fingerprint_hash = hashlib.sha256("".join(self.fonts).encode()).hexdigest()[:32]
        if not self.canvas_noise_seed:
            self.canvas_noise_seed = random.randint(1, 2**31 - 1)
    
    def _generate_user_agent(self) -> str:
        """Generate realistic user agent based on browser type and OS."""
        version = self.browser_version
        
        if self.browser_type == BrowserType.CHROME:
            if self.os_type == OSType.WINDOWS:
                return f"Mozilla/5.0 (Windows NT {self.os_version}; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36"
            elif self.os_type == OSType.MACOS:
                return f"Mozilla/5.0 (Macintosh; Intel Mac OS X {self.os_version.replace('.', '_')}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36"
            else:
                return f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36"
        
        elif self.browser_type == BrowserType.EDGE:
            if self.os_type == OSType.WINDOWS:
                return f"Mozilla/5.0 (Windows NT {self.os_version}; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36 Edg/{version}"
            elif self.os_type == OSType.MACOS:
                return f"Mozilla/5.0 (Macintosh; Intel Mac OS X {self.os_version.replace('.', '_')}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36 Edg/{version}"
            else:
                return f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36 Edg/{version}"
        
        elif self.browser_type == BrowserType.BRAVE:
            if self.os_type == OSType.WINDOWS:
                return f"Mozilla/5.0 (Windows NT {self.os_version}; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36"
            elif self.os_type == OSType.MACOS:
                return f"Mozilla/5.0 (Macintosh; Intel Mac OS X {self.os_version.replace('.', '_')}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36"
            else:
                return f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36"
        
        elif self.browser_type == BrowserType.OPERA:
            if self.os_type == OSType.WINDOWS:
                return f"Mozilla/5.0 (Windows NT {self.os_version}; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36 OPR/{version}"
            elif self.os_type == OSType.MACOS:
                return f"Mozilla/5.0 (Macintosh; Intel Mac OS X {self.os_version.replace('.', '_')}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36 OPR/{version}"
            else:
                return f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36 OPR/{version}"
        
        elif self.browser_type == BrowserType.FIREFOX:
            if self.os_type == OSType.WINDOWS:
                return f"Mozilla/5.0 (Windows NT {self.os_version}; Win64; x64; rv:{version}) Gecko/20100101 Firefox/{version}"
            elif self.os_type == OSType.MACOS:
                return f"Mozilla/5.0 (Macintosh; Intel Mac OS X {self.os_version.replace('.', '_')}; rv:{version}) Gecko/20100101 Firefox/{version}"
            else:
                return f"Mozilla/5.0 (X11; Linux x86_64; rv:{version}) Gecko/20100101 Firefox/{version}"
        
        return f"Mozilla/5.0 (Windows NT {self.os_version}; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36"
    
    def _generate_plugins(self) -> List[Dict[str, Any]]:
        """Generate realistic plugin list."""
        if self.browser_type in (BrowserType.CHROME, BrowserType.EDGE, BrowserType.BRAVE, BrowserType.OPERA):
            if self.os_type == OSType.WINDOWS:
                return [
                    {"name": "Chrome PDF Viewer", "filename": "internal-pdf-viewer", "description": "Portable Document Format", "version": ""},
                    {"name": "Chromium PDF Viewer", "filename": "mhjfbmdgcfkbbpaeojofohoefgiehjai", "description": "Portable Document Format", "version": ""},
                    {"name": "Native Client", "filename": "internal-nacl-plugin", "description": "Native Client Executable", "version": ""},
                ]
            elif self.os_type == OSType.MACOS:
                return [
                    {"name": "Chrome PDF Viewer", "filename": "internal-pdf-viewer", "description": "Portable Document Format", "version": ""},
                    {"name": "Native Client", "filename": "internal-nacl-plugin", "description": "Native Client Executable", "version": ""},
                ]
            elif self.os_type == OSType.LINUX:
                return [
                    {"name": "Chrome PDF Viewer", "filename": "internal-pdf-viewer", "description": "Portable Document Format", "version": ""},
                ]
        elif self.browser_type == BrowserType.FIREFOX:
            return [
                {"name": "PDF Viewer", "filename": "pdfjs", "description": "Portable Document Format", "version": ""},
            ]
        return []
    
    def _generate_mime_types(self) -> List[Dict[str, Any]]:
        """Generate realistic MIME types."""
        if self.browser_type in (BrowserType.CHROME, BrowserType.EDGE, BrowserType.BRAVE, BrowserType.OPERA):
            return [
                {"type": "application/pdf", "suffixes": "pdf", "description": "Portable Document Format", "enabledPlugin": "Chrome PDF Viewer"},
                {"type": "application/x-nacl", "suffixes": "nexe", "description": "Native Client Executable", "enabledPlugin": "Native Client"},
                {"type": "application/x-pnacl", "suffixes": "pexe", "description": "Portable Native Client Executable", "enabledPlugin": "Native Client"},
            ]
        elif self.browser_type == BrowserType.FIREFOX:
            return [
                {"type": "application/pdf", "suffixes": "pdf", "description": "Portable Document Format", "enabledPlugin": "PDF Viewer"},
            ]
        return []
    
    def _generate_media_devices(self) -> List[Dict[str, Any]]:
        """Generate realistic media devices with randomized IDs."""
        # Generate consistent but randomized device IDs
        rng = random.Random(self.canvas_noise_seed)
        
        audio_inputs = rng.randint(1, 3)
        audio_outputs = rng.randint(1, 3)
        video_inputs = rng.randint(0, 2)
        
        devices = []
        group_id = 1
        
        for i in range(audio_inputs):
            devices.append({
                "deviceId": f"{hashlib.md5(f'audioinput-{i}-{self.canvas_noise_seed}'.encode()).hexdigest()[:32]}",
                "kind": "audioinput",
                "label": f"Microphone {i+1}" if i > 0 else "Default - Microphone",
                "groupId": f"group{group_id}",
            })
            group_id += 1
        
        for i in range(audio_outputs):
            devices.append({
                "deviceId": f"{hashlib.md5(f'audiooutput-{i}-{self.canvas_noise_seed}'.encode()).hexdigest()[:32]}",
                "kind": "audiooutput",
                "label": f"Speaker {i+1}" if i > 0 else "Default - Speaker",
                "groupId": f"group{group_id}",
            })
            group_id += 1
        
        for i in range(video_inputs):
            devices.append({
                "deviceId": f"{hashlib.md5(f'videoinput-{i}-{self.canvas_noise_seed}'.encode()).hexdigest()[:32]}",
                "kind": "videoinput",
                "label": f"Camera {i+1}" if i > 0 else "Default - Camera",
                "groupId": f"group{group_id}",
            })
        
        return devices
    
    def _generate_client_hints(self) -> Dict[str, str]:
        """Generate comprehensive Sec-CH-UA headers."""
        version = self.browser_version
        major_version = version.split(".")[0]
        
        if self.browser_type == BrowserType.CHROME:
            brand = "Google Chrome"
            full_version = version
            full_version_list = f'"Google Chrome";v="{version}", "Chromium";v="{version}", "Not_A Brand";v="24"'
        elif self.browser_type == BrowserType.EDGE:
            brand = "Microsoft Edge"
            full_version = version
            full_version_list = f'"Microsoft Edge";v="{version}", "Chromium";v="{version}", "Not_A Brand";v="24"'
        elif self.browser_type == BrowserType.BRAVE:
            brand = "Brave"
            full_version = version
            full_version_list = f'"Brave";v="{version}", "Chromium";v="{version}", "Not_A Brand";v="24"'
        elif self.browser_type == BrowserType.OPERA:
            brand = "Opera"
            full_version = version
            full_version_list = f'"Opera";v="{version}", "Chromium";v="{version}", "Not_A Brand";v="24"'
        elif self.browser_type == BrowserType.FIREFOX:
            brand = "Firefox"
            full_version = version
            full_version_list = f'"Firefox";v="{version}"'
        else:
            brand = "Chromium"
            full_version = version
            full_version_list = f'"Chromium";v="{version}", "Not_A Brand";v="24"'
        
        platform_map = {
            OSType.WINDOWS: '"Windows"',
            OSType.MACOS: '"macOS"',
            OSType.LINUX: '"Linux"',
        }
        
        arch_map = {
            OSType.WINDOWS: '"x86"',
            OSType.MACOS: '"arm"',
            OSType.LINUX: '"x86"',
        }
        
        bitness_map = {
            OSType.WINDOWS: '"64"',
            OSType.MACOS: '"64"',
            OSType.LINUX: '"64"',
        }
        
        platform_version_map = {
            OSType.WINDOWS: f'"{self.os_version}"',
            OSType.MACOS: '"14.2.1"',
            OSType.LINUX: '""',
        }
        
        hints = {
            "sec-ch-ua": f'"{brand}";v="{major_version}", "Chromium";v="{major_version}", "Not_A Brand";v="24"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": platform_map.get(self.os_type, '"Windows"'),
            "sec-ch-ua-platform-version": platform_version_map.get(self.os_type, '"10.0.0"'),
            "sec-ch-ua-arch": arch_map.get(self.os_type, '"x86"'),
            "sec-ch-ua-bitness": bitness_map.get(self.os_type, '"64"'),
            "sec-ch-ua-full-version": f'"{full_version}"',
            "sec-ch-ua-full-version-list": full_version_list,
            "sec-ch-ua-model": '""',
            "sec-ch-ua-wow64": "?0" if self.os_type == OSType.WINDOWS else "?1",
        }
        
        if self.browser_type == BrowserType.FIREFOX:
            # Firefox doesn't send all these hints
            hints = {
                "sec-ch-ua": f'"Firefox";v="{major_version}"',
                "sec-ch-ua-mobile": "?0",
                "sec-ch-ua-platform": platform_map.get(self.os_type, '"Windows"'),
            }
        
        return hints
    
    def _generate_fonts(self) -> List[str]:
        """Generate randomized font list per fingerprint."""
        # Base fonts that exist on most systems
        base_fonts = [
            "Arial", "Arial Black", "Calibri", "Cambria", "Comic Sans MS",
            "Consolas", "Courier New", "Georgia", "Helvetica", "Impact",
            "Lucida Console", "Lucida Sans Unicode", "Microsoft Sans Serif",
            "Palatino Linotype", "Segoe UI", "Tahoma", "Times New Roman",
            "Trebuchet MS", "Verdana", "Symbol", "Webdings", "Wingdings",
        ]
        
        # OS-specific fonts
        os_fonts = {
            OSType.WINDOWS: [
                "Candara", "Constantia", "Corbel", "Franklin Gothic Medium",
                "Garamond", "Gotham", "Malgun Gothic", "Meiryo", "Microsoft YaHei",
                "SimSun", "SimHei", "NSimSun", "FangSong", "KaiTi",
            ],
            OSType.MACOS: [
                "American Typewriter", "Andale Mono", "Apple Chancery", "Avenir",
                "Avenir Next", "Baskerville", "Big Caslon", "Bradley Hand",
                "Brush Script MT", "Chalkboard SE", "Chalkduster", "Cochin",
                "Copperplate", "Courier", "Didot", "DIN Alternate", "DIN Condensed",
                "Futura", "Geneva", "Gill Sans", "Herculanum", "Hiragino Kaku Gothic ProN",
                "Hiragino Mincho ProN", "Hoefler Text", "Kailasa", "Kannada Sangam MN",
                "Kohinoor Bangla", "Kohinoor Devanagari", "Kohinoor Telugu",
                "Lao Sangam MN", "Malayalam Sangam MN", "Marker Felt", "Menlo",
                "Microsoft Sans Serif", "Monaco", "Noteworthy", "Optima",
                "Oriya Sangam MN", "Papyrus", "Party LET", "Phosphate", "Rockwell",
                "Savoye LET", "SignPainter", "Skia", "Snell Roundhand", "Superclarendon",
                "Tamil Sangam MN", "Telugu Sangam MN", "Thonburi", "Times",
                "Trebuchet MS", "Zapfino",
            ],
            OSType.LINUX: [
                "DejaVu Sans", "DejaVu Serif", "DejaVu Sans Mono", "FreeSans",
                "FreeSerif", "FreeMono", "Liberation Sans", "Liberation Serif",
                "Liberation Mono", "Noto Sans", "Noto Serif", "Noto Sans Mono",
                "Ubuntu", "Ubuntu Condensed", "Ubuntu Mono", "Cantarell",
                "Droid Sans", "Droid Serif", "Droid Sans Mono", "Roboto",
                "Roboto Condensed", "Roboto Mono", "Open Sans", "Source Sans Pro",
                "Source Serif Pro", "Source Code Pro", "Fira Sans", "Fira Mono",
                "Montserrat", "Lato", "Oxygen", "PT Sans", "PT Serif",
            ],
        }
        
        all_fonts = base_fonts + os_fonts.get(self.os_type, [])
        
        # Randomly select a subset (15-25 fonts)
        rng = random.Random(self.canvas_noise_seed + hash(self.browser_type.value))
        num_fonts = rng.randint(15, 25)
        selected = rng.sample(all_fonts, min(num_fonts, len(all_fonts)))
        
        # Sort for consistency
        return sorted(selected)
    
    def to_playwright_context_options(self) -> Dict[str, Any]:
        """Convert to Playwright browser context options."""
        return {
            "user_agent": self.user_agent,
            "viewport": {"width": self.viewport_width, "height": self.viewport_height},
            "screen": {
                "width": self.screen_width,
                "height": self.screen_height,
                "colorDepth": self.screen_color_depth,
            },
            "device_scale_factor": self.screen_pixel_ratio,
            "is_mobile": False,
            "has_touch": self.max_touch_points > 0,
            "locale": self.language,
            "timezone_id": self.timezone,
            "geolocation": None,
            "permissions": ["microphone"],
            "color_scheme": self.color_scheme,
            "reduced_motion": self.reduced_motion,
            "forced_colors": self.forced_colors,
        }
    
    def to_cdp_commands(self) -> List[Dict[str, Any]]:
        """Generate CDP commands to apply fingerprint."""
        commands = []
        
        # --- Navigator properties ---
        nav_props = f"""
            Object.defineProperty(navigator, 'hardwareConcurrency', {{get: () => {self.hardware_concurrency}}});
            Object.defineProperty(navigator, 'deviceMemory', {{get: () => {self.device_memory}}});
            Object.defineProperty(navigator, 'maxTouchPoints', {{get: () => {self.max_touch_points}}});
            Object.defineProperty(navigator, 'platform', {{get: () => '{self.platform}'}});
            Object.defineProperty(navigator, 'language', {{get: () => '{self.language}'}});
            Object.defineProperty(navigator, 'languages', {{get: () => {json.dumps(self.languages)}}});
            Object.defineProperty(navigator, 'doNotTrack', {{get: () => {repr(self.do_not_track)}}});
            Object.defineProperty(navigator, 'connection', {{get: () => ({{
                effectiveType: '{self.connection_effective_type}',
                rtt: {self.connection_rtt},
                downlink: {self.connection_downlink},
                downlinkMax: {self.connection_downlink_max},
                type: '{self.connection_type}',
                saveData: {str(self.connection_save_data).lower()},
                addEventListener: () => {{}},
                removeEventListener: () => {{}},
                dispatchEvent: () => true
            }})}});
            Object.defineProperty(navigator, 'cookieStore', {{get: () => undefined}});
            Object.defineProperty(navigator, 'mediaDevices', {{get: () => {{enumerateDevices: () => Promise.resolve({json.dumps(self.media_devices)})}}}});
            Object.defineProperty(navigator, 'permissions', {{get: () => {{query: function(perm) {{ return Promise.resolve({{state: 'prompt'}}); }} }}}});
            Object.defineProperty(navigator, 'plugins', {{get: () => {json.dumps(self.plugins)}}});
            Object.defineProperty(navigator, 'mimeTypes', {{get: () => {json.dumps(self.mime_types)}}});
            Object.defineProperty(navigator, 'userAgent', {{get: () => '{self.user_agent}'}});
            Object.defineProperty(navigator, 'appVersion', {{get: () => '{self.user_agent}'}});
            Object.defineProperty(navigator, 'appName', {{get: () => 'Netscape'}});
            Object.defineProperty(navigator, 'vendor', {{get: () => 'Google Inc.'}});
            Object.defineProperty(navigator, 'vendorSub', {{get: () => ''}});
            Object.defineProperty(navigator, 'product', {{get: () => 'Gecko'}});
            Object.defineProperty(navigator, 'productSub', {{get: () => '20030107'}});
            Object.defineProperty(navigator, 'buildID', {{get: () => '{self.browser_build_id}'}});
            Object.defineProperty(navigator, 'oscpu', {{get: () => '{self.os_version}'}});
        """
        commands.append({
            "method": "Page.addScriptToEvaluateOnNewDocument",
            "params": {"source": nav_props}
        })
        
        # --- Screen properties ---
        screen_props = f"""
            Object.defineProperty(screen, 'width', {{get: () => {self.screen_width}}});
            Object.defineProperty(screen, 'height', {{get: () => {self.screen_height}}});
            Object.defineProperty(screen, 'colorDepth', {{get: () => {self.screen_color_depth}}});
            Object.defineProperty(screen, 'pixelDepth', {{get: () => {self.screen_color_depth}}});
            Object.defineProperty(screen, 'availWidth', {{get: () => {self.screen_avail_width}}});
            Object.defineProperty(screen, 'availHeight', {{get: () => {self.screen_avail_height}}});
            Object.defineProperty(screen, 'orientation', {{get: () => ({{
                type: '{self.screen_orientation}',
                angle: 0,
                onchange: null
            }})}});
            Object.defineProperty(window, 'devicePixelRatio', {{get: () => {self.screen_pixel_ratio}}});
            Object.defineProperty(window, 'innerWidth', {{get: () => {self.viewport_width}}});
            Object.defineProperty(window, 'innerHeight', {{get: () => {self.viewport_height}}});
            Object.defineProperty(window, 'outerWidth', {{get: () => {self.screen_width}}});
            Object.defineProperty(window, 'outerHeight', {{get: () => {self.screen_height}}});
            Object.defineProperty(window, 'screenX', {{get: () => 0}});
            Object.defineProperty(window, 'screenY', {{get: () => 0}});
        """
        commands.append({
            "method": "Page.addScriptToEvaluateOnNewDocument",
            "params": {"source": screen_props}
        })
        
        # --- WebGL fingerprinting protection ---
        webgl_props = f"""
            const getParameter = WebGLRenderingContext.prototype.getParameter;
            WebGLRenderingContext.prototype.getParameter = function(parameter) {{
                // VENDOR
                if (parameter === 37445) return '{self.webgl_vendor}';
                // RENDERER
                if (parameter === 37446) return '{self.webgl_renderer}';
                // VERSION
                if (parameter === 37447) return '{self.webgl_version}';
                // SHADING_LANGUAGE_VERSION
                if (parameter === 35724) return '{self.webgl_shading_language_version}';
                // MAX_TEXTURE_SIZE
                if (parameter === 3379) return {self.webgl_max_texture_size};
                // MAX_VERTEX_ATTRIBS
                if (parameter === 34921) return {self.webgl_max_vertex_attribs};
                // MAX_VERTEX_UNIFORM_VECTORS
                if (parameter === 36347) return {self.webgl_max_vertex_uniform_vectors};
                // MAX_FRAGMENT_UNIFORM_VECTORS
                if (parameter === 36349) return {self.webgl_max_fragment_uniform_vectors};
                // MAX_VARYING_VECTORS
                if (parameter === 36348) return {self.webgl_max_varying_vectors};
                // MAX_TEXTURE_IMAGE_UNITS
                if (parameter === 34930) return {self.webgl_max_texture_image_units};
                // MAX_COMBINED_TEXTURE_IMAGE_UNITS
                if (parameter === 35661) return {self.webgl_max_combined_texture_image_units};
                // MAX_CUBE_MAP_TEXTURE_SIZE
                if (parameter === 34076) return {self.webgl_max_cube_map_texture_size};
                // MAX_RENDERBUFFER_SIZE
                if (parameter === 34024) return {self.webgl_max_renderbuffer_size};
                // MAX_VIEWPORT_DIMS
                if (parameter === 3386) return [{self.webgl_max_viewport_dims[0]}, {self.webgl_max_viewport_dims[1]}];
                // ALIASED_LINE_WIDTH_RANGE
                if (parameter === 33901) return [{self.webgl_aliased_line_width_range[0]}, {self.webgl_aliased_line_width_range[1]}];
                // ALIASED_POINT_SIZE_RANGE
                if (parameter === 33902) return [{self.webgl_aliased_point_size_range[0]}, {self.webgl_aliased_point_size_range[1]}];
                // DEPTH_BITS
                if (parameter === 3402) return {self.webgl_depth_bits};
                // STENCIL_BITS
                if (parameter === 3401) return {self.webgl_stencil_bits};
                // ALPHA_BITS
                if (parameter === 3403) return {self.webgl_alpha_bits};
                // RED_BITS
                if (parameter === 3404) return {self.webgl_red_bits};
                // GREEN_BITS
                if (parameter === 3405) return {self.webgl_green_bits};
                // BLUE_BITS
                if (parameter === 3406) return {self.webgl_blue_bits};
                return getParameter.apply(this, arguments);
            }};
            const getParameter2 = WebGL2RenderingContext.prototype.getParameter;
            WebGL2RenderingContext.prototype.getParameter = function(parameter) {{
                if (parameter === 37445) return '{self.webgl_vendor}';
                if (parameter === 37446) return '{self.webgl_renderer}';
                if (parameter === 37447) return '{self.webgl2_version}';
                if (parameter === 35724) return '{self.webgl2_shading_language_version}';
                if (parameter === 3379) return {self.webgl_max_texture_size};
                if (parameter === 34921) return {self.webgl_max_vertex_attribs};
                if (parameter === 36347) return {self.webgl_max_vertex_uniform_vectors};
                if (parameter === 36349) return {self.webgl_max_fragment_uniform_vectors};
                if (parameter === 36348) return {self.webgl_max_varying_vectors};
                if (parameter === 34930) return {self.webgl_max_texture_image_units};
                if (parameter === 35661) return {self.webgl_max_combined_texture_image_units};
                if (parameter === 34076) return {self.webgl_max_cube_map_texture_size};
                if (parameter === 34024) return {self.webgl_max_renderbuffer_size};
                if (parameter === 3386) return [{self.webgl_max_viewport_dims[0]}, {self.webgl_max_viewport_dims[1]}];
                if (parameter === 33901) return [{self.webgl_aliased_line_width_range[0]}, {self.webgl_aliased_line_width_range[1]}];
                if (parameter === 33902) return [{self.webgl_aliased_point_size_range[0]}, {self.webgl_aliased_point_size_range[1]}];
                if (parameter === 3402) return {self.webgl_depth_bits};
                if (parameter === 3401) return {self.webgl_stencil_bits};
                if (parameter === 3403) return {self.webgl_alpha_bits};
                if (parameter === 3404) return {self.webgl_red_bits};
                if (parameter === 3405) return {self.webgl_green_bits};
                if (parameter === 3406) return {self.webgl_blue_bits};
                return getParameter2.apply(this, arguments);
            }};
            
            // Also override getExtension to prevent fingerprinting
            const getExtension = WebGLRenderingContext.prototype.getExtension;
            WebGLRenderingContext.prototype.getExtension = function(name) {{
                // Return only standard extensions
                const allowed = [
                    'OES_texture_float', 'OES_texture_half_float', 'OES_standard_derivatives',
                    'OES_vertex_array_object', 'WEBGL_color_buffer_float', 'WEBGL_compressed_texture_s3tc',
                    'WEBGL_compressed_texture_s3tc_srgb', 'WEBGL_debug_renderer_info',
                    'WEBGL_debug_shaders', 'WEBGL_depth_texture', 'WEBGL_draw_buffers',
                    'WEBGL_lose_context', 'WEBGL_multi_draw', 'ANGLE_instanced_arrays',
                    'EXT_blend_minmax', 'EXT_color_buffer_float', 'EXT_color_buffer_half_float',
                    'EXT_disjoint_timer_query', 'EXT_float_blend', 'EXT_frag_depth',
                    'EXT_sRGB', 'EXT_shader_texture_lod', 'EXT_texture_compression_bptc',
                    'EXT_texture_compression_rgtc', 'EXT_texture_filter_anisotropic',
                    'EXT_texture_norm16', 'OES_element_index_uint', 'OES_fbo_render_mipmap',
                    'OES_texture_float_linear', 'OES_texture_half_float_linear'
                ];
                if (allowed.includes(name)) {{
                    return getExtension.apply(this, arguments);
                }}
                return null;
            }};
        """
        commands.append({
            "method": "Page.addScriptToEvaluateOnNewDocument",
            "params": {"source": webgl_props}
        })
        
        # --- Canvas fingerprinting protection (advanced) ---
        canvas_props = f"""
            const canvasNoiseSeed = {self.canvas_noise_seed};
            const canvasNoiseAmount = {self.canvas_noise};
            
            // Deterministic noise function using seed
            function seededRandom(seed) {{
                const x = Math.sin(seed) * 10000;
                return x - Math.floor(x);
            }}
            
            function applyCanvasNoise(ctx, width, height) {{
                if (!ctx) return;
                const imageData = ctx.getImageData(0, 0, width, height);
                const data = imageData.data;
                for (let i = 0; i < data.length; i += 4) {{
                    const pixelSeed = canvasNoiseSeed + Math.floor(i / 4);
                    const noise = (seededRandom(pixelSeed) - 0.5) * canvasNoiseAmount * 255;
                    data[i] = Math.min(255, Math.max(0, data[i] + noise));
                    data[i+1] = Math.min(255, Math.max(0, data[i+1] + noise));
                    data[i+2] = Math.min(255, Math.max(0, data[i+2] + noise));
                }}
                ctx.putImageData(imageData, 0, 0);
            }}
            
            const originalToDataURL = HTMLCanvasElement.prototype.toDataURL;
            HTMLCanvasElement.prototype.toDataURL = function(type, quality) {{
                const ctx = this.getContext('2d');
                if (ctx) {{
                    applyCanvasNoise(ctx, this.width, this.height);
                }}
                return originalToDataURL.apply(this, arguments);
            }};
            
            const originalToBlob = HTMLCanvasElement.prototype.toBlob;
            HTMLCanvasElement.prototype.toBlob = function(callback, type, quality) {{
                const ctx = this.getContext('2d');
                if (ctx) {{
                    applyCanvasNoise(ctx, this.width, this.height);
                }}
                return originalToBlob.apply(this, arguments);
            }};
            
            const originalGetImageData = CanvasRenderingContext2D.prototype.getImageData;
            CanvasRenderingContext2D.prototype.getImageData = function(sx, sy, sw, sh) {{
                const imageData = originalGetImageData.apply(this, arguments);
                applyCanvasNoise(this, sw, sh);
                return imageData;
            }};
            
            // Font fingerprint protection
            const originalMeasureText = CanvasRenderingContext2D.prototype.measureText;
            CanvasRenderingContext2D.prototype.measureText = function(text) {{
                const metrics = originalMeasureText.apply(this, arguments);
                const noise = (seededRandom(canvasNoiseSeed + text.length) - 0.5) * 0.0001;
                metrics.width += noise;
                return metrics;
            }};
        """
        commands.append({
            "method": "Page.addScriptToEvaluateOnNewDocument",
            "params": {"source": canvas_props}
        })
        
        # --- AudioContext fingerprinting protection ---
        audio_props = f"""
            const audioFingerprintAmount = {self.audio_context_fingerprint};
            
            const originalCreateOscillator = AudioContext.prototype.createOscillator;
            AudioContext.prototype.createOscillator = function() {{
                const oscillator = originalCreateOscillator.apply(this, arguments);
                const originalStart = oscillator.start;
                oscillator.start = function(when) {{
                    const noise = (Math.random() - 0.5) * audioFingerprintAmount;
                    oscillator.frequency.value += noise;
                    return originalStart.call(this, when);
                }};
                return oscillator;
            }};
            
            const originalCreateAnalyser = AudioContext.prototype.createAnalyser;
            AudioContext.prototype.createAnalyser = function() {{
                const analyser = originalCreateAnalyser.apply(this, arguments);
                const originalGetFloatFrequencyData = analyser.getFloatFrequencyData;
                analyser.getFloatFrequencyData = function(array) {{
                    originalGetFloatFrequencyData.apply(this, arguments);
                    for (let i = 0; i < array.length; i++) {{
                        array[i] += (Math.random() - 0.5) * audioFingerprintAmount * 10;
                    }}
                }};
                const originalGetByteFrequencyData = analyser.getByteFrequencyData;
                analyser.getByteFrequencyData = function(array) {{
                    originalGetByteFrequencyData.apply(this, arguments);
                    for (let i = 0; i < array.length; i++) {{
                        const noise = Math.floor((Math.random() - 0.5) * audioFingerprintAmount * 255);
                        array[i] = Math.min(255, Math.max(0, array[i] + noise));
                    }}
                }};
                return analyser;
            }};
            
            const originalCreateBuffer = AudioContext.prototype.createBuffer;
            AudioContext.prototype.createBuffer = function(numberOfChannels, length, sampleRate) {{
                const buffer = originalCreateBuffer.apply(this, arguments);
                // Slight sample rate variation
                if (sampleRate === 44100) sampleRate = {self.audio_sample_rate};
                return buffer;
            }};
            
            // Override sampleRate getter
            Object.defineProperty(AudioContext.prototype, 'sampleRate', {{
                get: function() {{ return {self.audio_sample_rate}; }}
            }});
        """
        commands.append({
            "method": "Page.addScriptToEvaluateOnNewDocument",
            "params": {"source": audio_props}
        })
        
        # --- Battery API ---
        battery_props = f"""
            navigator.getBattery = function() {{
                return Promise.resolve({{
                    charging: {str(self.battery_charging).lower()},
                    chargingTime: {self.battery_charging_time},
                    dischargingTime: {self.battery_discharging_time if self.battery_discharging_time != float('inf') else 'Infinity'},
                    level: {self.battery_level},
                    addEventListener: () => {{}},
                    removeEventListener: () => {{}},
                    dispatchEvent: () => true
                }});
            }};
        """
        commands.append({
            "method": "Page.addScriptToEvaluateOnNewDocument",
            "params": {"source": battery_props}
        })
        
        # --- Client hints via fetch interception ---
        hint_headers = ", ".join([f'"{k}": "{v}"' for k, v in self.client_hints.items()])
        client_hints_props = f"""
            const originalFetch = window.fetch;
            window.fetch = function(url, options = {{}}) {{
                options.headers = options.headers || {{}};
                const hints = {{{hint_headers}}};
                for (const [key, value] of Object.entries(hints)) {{
                    if (!options.headers[key]) {{
                        options.headers[key] = value;
                    }}
                }}
                return originalFetch.apply(this, [url, options]);
            }};
            
            // Also intercept XMLHttpRequest
            const originalXHROpen = XMLHttpRequest.prototype.open;
            XMLHttpRequest.prototype.open = function(method, url, async, user, password) {{
                this._url = url;
                return originalXHROpen.apply(this, arguments);
            }};
            const originalXHRSetRequestHeader = XMLHttpRequest.prototype.setRequestHeader;
            XMLHttpRequest.prototype.setRequestHeader = function(header, value) {{
                const hints = {{{hint_headers}}};
                if (header.toLowerCase() in hints && !this._hintsApplied) {{
                    for (const [key, val] of Object.entries(hints)) {{
                        if (!this.getResponseHeader(key)) {{
                            originalXHRSetRequestHeader.call(this, key, val);
                        }}
                    }}
                    this._hintsApplied = true;
                }}
                return originalXHRSetRequestHeader.apply(this, arguments);
            }};
        """
        commands.append({
            "method": "Page.addScriptToEvaluateOnNewDocument",
            "params": {"source": client_hints_props}
        })
        
        # --- WebRTC IP leak prevention ---
        webrtc_props = f"""
            // Prevent WebRTC IP leaks
            if ({str(self.webrtc_prevent_leak).lower()}) {{
                const originalRTCPeerConnection = window.RTCPeerConnection;
                window.RTCPeerConnection = function(config) {{
                    // Force IP handling policy
                    if (config && config.iceServers) {{
                        config.iceServers = config.iceServers.filter(s => s.urls && !s.urls.includes('stun:'));
                    }}
                    config = config || {{}};
                    config.iceTransportPolicy = '{self.webrtc_ip_handling}';
                    return new originalRTCPeerConnection(config);
                }};
                
                // Block createDataChannel to prevent fingerprinting
                const originalCreateDataChannel = originalRTCPeerConnection.prototype.createDataChannel;
                originalRTCPeerConnection.prototype.createDataChannel = function(label, options) {{
                    return originalCreateDataChannel.call(this, label, options);
                }};
            }}
        """
        commands.append({
            "method": "Page.addScriptToEvaluateOnNewDocument",
            "params": {"source": webrtc_props}
        })
        
        # --- Font enumeration protection ---
        font_props = f"""
            // Protect font enumeration
            const originalFonts = document.fonts;
            if (originalFonts) {{
                const originalCheck = originalFonts.check;
                originalFonts.check = function(font, text) {{
                    // Only allow fonts we know about
                    const allowedFonts = {json.dumps(self.fonts)};
                    const fontFamily = font.split(' ').pop().replace(/['"]/g, '');
                    if (!allowedFonts.some(f => f.toLowerCase() === fontFamily.toLowerCase())) {{
                        return false;
                    }}
                    return originalCheck.apply(this, arguments);
                }};
            }}
        """
        commands.append({
            "method": "Page.addScriptToEvaluateOnNewDocument",
            "params": {"source": font_props}
        })
        
        # --- Performance timing noise ---
        timing_props = f"""
            // Add noise to performance timing
            const timingOffset = {self.performance_timing_offset};
            if (window.performance && window.performance.timing) {{
                const originalTiming = window.performance.timing;
                const handler = {{
                    get: function(target, prop) {{
                        const value = target[prop];
                        if (typeof value === 'number' && value > 0) {{
                            return value + timingOffset;
                        }}
                        return value;
                    }}
                }};
                window.performance.timing = new Proxy(originalTiming, handler);
            }}
        """
        commands.append({
            "method": "Page.addScriptToEvaluateOnNewDocument",
            "params": {"source": timing_props}
        })
        
        return commands
    
    def to_dict(self) -> Dict[str, Any]:
        """Serialize to dictionary."""
        return {
            "browser_type": self.browser_type.value,
            "browser_version": self.browser_version,
            "user_agent": self.user_agent,
            "browser_build_id": self.browser_build_id,
            "os_type": self.os_type.value,
            "os_version": self.os_version,
            "platform": self.platform,
            "os_build": self.os_build,
            "screen_width": self.screen_width,
            "screen_height": self.screen_height,
            "screen_color_depth": self.screen_color_depth,
            "screen_pixel_ratio": self.screen_pixel_ratio,
            "viewport_width": self.viewport_width,
            "viewport_height": self.viewport_height,
            "screen_orientation": self.screen_orientation,
            "screen_avail_width": self.screen_avail_width,
            "screen_avail_height": self.screen_avail_height,
            "hardware_concurrency": self.hardware_concurrency,
            "device_memory": self.device_memory,
            "max_touch_points": self.max_touch_points,
            "cpu_architecture": self.cpu_architecture,
            "cpu_cores_physical": self.cpu_cores_physical,
            "cpu_cores_logical": self.cpu_cores_logical,
            "cpu_brand": self.cpu_brand,
            "gpu_vendor": self.gpu_vendor,
            "gpu_renderer": self.gpu_renderer,
            "gpu_driver_version": self.gpu_driver_version,
            "gpu_vram": self.gpu_vram,
            "language": self.language,
            "languages": self.languages,
            "timezone": self.timezone,
            "timezone_offset": self.timezone_offset,
            "region": self.region,
            "webgl_vendor": self.webgl_vendor,
            "webgl_renderer": self.webgl_renderer,
            "webgl_version": self.webgl_version,
            "webgl2_version": self.webgl2_version,
            "webgl_shading_language_version": self.webgl_shading_language_version,
            "webgl2_shading_language_version": self.webgl2_shading_language_version,
            "webgl_max_texture_size": self.webgl_max_texture_size,
            "webgl_max_vertex_attribs": self.webgl_max_vertex_attribs,
            "webgl_max_vertex_uniform_vectors": self.webgl_max_vertex_uniform_vectors,
            "webgl_max_fragment_uniform_vectors": self.webgl_max_fragment_uniform_vectors,
            "webgl_max_varying_vectors": self.webgl_max_varying_vectors,
            "webgl_max_texture_image_units": self.webgl_max_texture_image_units,
            "webgl_max_combined_texture_image_units": self.webgl_max_combined_texture_image_units,
            "webgl_max_cube_map_texture_size": self.webgl_max_cube_map_texture_size,
            "webgl_max_renderbuffer_size": self.webgl_max_renderbuffer_size,
            "webgl_max_viewport_dims": self.webgl_max_viewport_dims,
            "webgl_aliased_line_width_range": self.webgl_aliased_line_width_range,
            "webgl_aliased_point_size_range": self.webgl_aliased_point_size_range,
            "webgl_depth_bits": self.webgl_depth_bits,
            "webgl_stencil_bits": self.webgl_stencil_bits,
            "webgl_alpha_bits": self.webgl_alpha_bits,
            "webgl_red_bits": self.webgl_red_bits,
            "webgl_green_bits": self.webgl_green_bits,
            "webgl_blue_bits": self.webgl_blue_bits,
            "canvas_noise": self.canvas_noise,
            "canvas_noise_seed": self.canvas_noise_seed,
            "canvas_font_fingerprint": self.canvas_font_fingerprint,
            "audio_context_fingerprint": self.audio_context_fingerprint,
            "audio_sample_rate": self.audio_sample_rate,
            "audio_channel_count": self.audio_channel_count,
            "audio_output_latency": self.audio_output_latency,
            "permissions": self.permissions,
            "plugins": self.plugins,
            "mime_types": self.mime_types,
            "battery_charging": self.battery_charging,
            "battery_level": self.battery_level,
            "battery_charging_time": self.battery_charging_time,
            "battery_discharging_time": (None if self.battery_discharging_time == float("inf") else self.battery_discharging_time),
            "connection_type": self.connection_type,
            "connection_downlink": self.connection_downlink,
            "connection_downlink_max": self.connection_downlink_max,
            "connection_rtt": self.connection_rtt,
            "connection_effective_type": self.connection_effective_type,
            "connection_save_data": self.connection_save_data,
            "webrtc_ice_servers": self.webrtc_ice_servers,
            "webrtc_ip_handling": self.webrtc_ip_handling,
            "webrtc_prevent_leak": self.webrtc_prevent_leak,
            "fonts": self.fonts,
            "font_fingerprint_hash": self.font_fingerprint_hash,
            "media_devices": self.media_devices,
            "client_hints": self.client_hints,
            "local_storage_enabled": self.local_storage_enabled,
            "session_storage_enabled": self.session_storage_enabled,
            "indexed_db_enabled": self.indexed_db_enabled,
            "cookie_store_enabled": self.cookie_store_enabled,
            "cookies_enabled": self.cookies_enabled,
            "third_party_cookies": self.third_party_cookies,
            "do_not_track": self.do_not_track,
            "reduced_motion": self.reduced_motion,
            "forced_colors": self.forced_colors,
            "color_scheme": self.color_scheme,
            "prefers_contrast": self.prefers_contrast,
            "performance_timing_offset": self.performance_timing_offset,
        }


class FingerprintGenerator:
    """Generates unique fingerprints for each browser instance with high entropy."""
    
    # Realistic Chrome versions (recent)
    CHROME_VERSIONS = [
        "131.0.0.0", "130.0.0.0", "129.0.0.0", "128.0.0.0",
        "127.0.0.0", "126.0.0.0", "125.0.0.0", "124.0.0.0",
    ]
    
    # Realistic Edge versions
    EDGE_VERSIONS = [
        "131.0.0.0", "130.0.0.0", "129.0.0.0", "128.0.0.0",
    ]
    
    # Firefox versions
    FIREFOX_VERSIONS = [
        "131.0", "130.0", "129.0", "128.0", "127.0", "126.0",
    ]
    
    # Screen resolutions (common)
    SCREEN_RESOLUTIONS = [
        (1920, 1080), (1366, 768), (1536, 864), (1440, 900),
        (1280, 720), (1600, 900), (2560, 1440), (3840, 2160),
        (1280, 800), (1680, 1050), (1920, 1200), (1600, 1024),
        (1280, 1024), (1440, 1050), (1680, 945), (1920, 1080),
    ]
    
    # Viewport sizes (common browser window sizes)
    VIEWPORT_SIZES = [
        (1280, 720), (1366, 768), (1440, 900), (1536, 864),
        (1600, 900), (1280, 800), (1920, 1080), (1024, 768),
        (1440, 810), (1600, 864), (1280, 768), (1536, 768),
    ]
    
    # Hardware concurrency values (common CPU core counts)
    HARDWARE_CONCURRENCY = [2, 4, 6, 8, 12, 16, 24, 32]
    
    # Device memory values (GB)
    DEVICE_MEMORY = [2, 4, 6, 8, 12, 16, 24, 32, 64]
    
    # CPU models by OS
    CPU_MODELS = {
        OSType.WINDOWS: [
            "Intel(R) Core(TM) i3-10100 CPU @ 3.60GHz",
            "Intel(R) Core(TM) i5-10400 CPU @ 2.90GHz",
            "Intel(R) Core(TM) i5-11400 CPU @ 2.60GHz",
            "Intel(R) Core(TM) i5-12400 CPU @ 2.50GHz",
            "Intel(R) Core(TM) i7-10700 CPU @ 2.90GHz",
            "Intel(R) Core(TM) i7-11700 CPU @ 2.50GHz",
            "Intel(R) Core(TM) i7-12700 CPU @ 2.10GHz",
            "Intel(R) Core(TM) i7-13700 CPU @ 2.10GHz",
            "Intel(R) Core(TM) i9-10900 CPU @ 2.80GHz",
            "Intel(R) Core(TM) i9-11900 CPU @ 2.50GHz",
            "Intel(R) Core(TM) i9-12900 CPU @ 2.40GHz",
            "Intel(R) Core(TM) i9-13900 CPU @ 2.00GHz",
            "AMD Ryzen 3 3100 4-Core Processor",
            "AMD Ryzen 5 3600 6-Core Processor",
            "AMD Ryzen 5 5600X 6-Core Processor",
            "AMD Ryzen 7 3700X 8-Core Processor",
            "AMD Ryzen 7 5800X 8-Core Processor",
            "AMD Ryzen 9 3900X 12-Core Processor",
            "AMD Ryzen 9 5900X 12-Core Processor",
            "AMD Ryzen 9 7900X 12-Core Processor",
        ],
        OSType.MACOS: [
            "Apple M1",
            "Apple M1 Pro",
            "Apple M1 Max",
            "Apple M1 Ultra",
            "Apple M2",
            "Apple M2 Pro",
            "Apple M2 Max",
            "Apple M2 Ultra",
            "Apple M3",
            "Apple M3 Pro",
            "Apple M3 Max",
            "Intel Core i5-1038NG7 @ 2.00GHz",
            "Intel Core i7-1068NG7 @ 2.30GHz",
            "Intel Core i9-10910 @ 3.60GHz",
        ],
        OSType.LINUX: [
            "Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz",
            "Intel(R) Core(TM) i7-8550U CPU @ 1.80GHz",
            "Intel(R) Core(TM) i7-10510U CPU @ 1.80GHz",
            "AMD Ryzen 5 4500U 6-Core Processor",
            "AMD Ryzen 7 4700U 8-Core Processor",
            "AMD Ryzen 5 5600X 6-Core Processor",
            "AMD Ryzen 7 5800X 8-Core Processor",
            "Intel(R) Xeon(R) CPU E5-2680 v4 @ 2.40GHz",
        ],
    }
    
    # Timezones
    TIMEZONES = [
        ("Europe/Moscow", -180, "ru-RU", "RU"),
        ("Europe/London", 0, "en-GB", "GB"),
        ("Europe/Berlin", -60, "de-DE", "DE"),
        ("Europe/Paris", -60, "fr-FR", "FR"),
        ("Europe/Amsterdam", -60, "nl-NL", "NL"),
        ("Europe/Madrid", -60, "es-ES", "ES"),
        ("Europe/Rome", -60, "it-IT", "IT"),
        ("Europe/Warsaw", -60, "pl-PL", "PL"),
        ("America/New_York", 300, "en-US", "US"),
        ("America/Los_Angeles", 480, "en-US", "US"),
        ("America/Chicago", 360, "en-US", "US"),
        ("America/Denver", 420, "en-US", "US"),
        ("America/Toronto", 300, "en-CA", "CA"),
        ("America/Vancouver", 480, "en-CA", "CA"),
        ("America/Sao_Paulo", 180, "pt-BR", "BR"),
        ("Asia/Tokyo", -540, "ja-JP", "JP"),
        ("Asia/Shanghai", -480, "zh-CN", "CN"),
        ("Asia/Seoul", -540, "ko-KR", "KR"),
        ("Asia/Singapore", -480, "en-SG", "SG"),
        ("Australia/Sydney", -660, "en-AU", "AU"),
        ("Australia/Melbourne", -660, "en-AU", "AU"),
    ]
    
    # Languages
    LANGUAGE_SETS = {
        "ru-RU": ["ru-RU", "ru", "en-US", "en"],
        "en-US": ["en-US", "en"],
        "en-GB": ["en-GB", "en"],
        "en-CA": ["en-CA", "en-US", "en"],
        "en-AU": ["en-AU", "en"],
        "de-DE": ["de-DE", "de", "en-US", "en"],
        "fr-FR": ["fr-FR", "fr", "en-US", "en"],
        "es-ES": ["es-ES", "es", "en-US", "en"],
        "it-IT": ["it-IT", "it", "en-US", "en"],
        "pt-BR": ["pt-BR", "pt", "en-US", "en"],
        "ja-JP": ["ja-JP", "ja", "en-US", "en"],
        "zh-CN": ["zh-CN", "zh", "en-US", "en"],
        "ko-KR": ["ko-KR", "ko", "en-US", "en"],
        "nl-NL": ["nl-NL", "nl", "en-US", "en"],
        "pl-PL": ["pl-PL", "pl", "en-US", "en"],
    }
    
    def __init__(self, seed: Optional[int] = None):
        self._rng = random.Random(seed)
        self._used_fingerprints: set = set()
    
    def generate(self, browser_index: int, proxy_country: str = "US") -> FingerprintConfig:
        """Generate a unique fingerprint for a browser with maximum entropy."""
        # Use proxy country to influence timezone/language
        timezone_info = self._get_timezone_for_country(proxy_country)
        
        # Select browser type (realistic distribution)
        browser_type = self._select_browser_type()
        
        # Select OS (realistic distribution)
        os_type = self._select_os_type()
        
        # Generate unique fingerprint
        attempts = 0
        while attempts < 100:
            fp = self._create_fingerprint(browser_type, os_type, timezone_info, browser_index)
            fingerprint_hash = self._hash_fingerprint(fp)
            
            if fingerprint_hash not in self._used_fingerprints:
                self._used_fingerprints.add(fingerprint_hash)
                return fp
            
            attempts += 1
        
        # If we couldn't generate unique, return anyway
        return fp
    
    def _hash_fingerprint(self, fp: FingerprintConfig) -> str:
        """Create a hash of the fingerprint for uniqueness checking."""
        data = fp.to_dict()
        # Remove user agent from hash (it's derived)
        data.pop('user_agent', None)
        serialized = str(sorted(data.items()))
        return hashlib.sha256(serialized.encode()).hexdigest()[:16]
    
    def _select_browser_type(self) -> BrowserType:
        """Select browser type with realistic distribution."""
        rand = self._rng.random()
        if rand < 0.70:
            return BrowserType.CHROME
        elif rand < 0.82:
            return BrowserType.EDGE
        elif rand < 0.88:
            return BrowserType.BRAVE
        elif rand < 0.93:
            return BrowserType.OPERA
        elif rand < 0.97:
            return BrowserType.FIREFOX
        else:
            return BrowserType.CHROMIUM
    
    def _select_os_type(self) -> OSType:
        """Select OS type with realistic distribution."""
        rand = self._rng.random()
        if rand < 0.72:
            return OSType.WINDOWS
        elif rand < 0.88:
            return OSType.MACOS
        else:
            return OSType.LINUX
    
    def _get_timezone_for_country(self, country: str) -> tuple:
        """Get appropriate timezone for a country code."""
        country_timezones = {
            "US": [
                ("America/New_York", 300, "en-US", "US"),
                ("America/Los_Angeles", 480, "en-US", "US"),
                ("America/Chicago", 360, "en-US", "US"),
                ("America/Denver", 420, "en-US", "US"),
            ],
            "GB": [("Europe/London", 0, "en-GB", "GB")],
            "DE": [("Europe/Berlin", -60, "de-DE", "DE")],
            "FR": [("Europe/Paris", -60, "fr-FR", "FR")],
            "NL": [("Europe/Amsterdam", -60, "nl-NL", "NL")],
            "CA": [
                ("America/Toronto", 300, "en-CA", "CA"),
                ("America/Vancouver", 480, "en-CA", "CA"),
            ],
            "AU": [
                ("Australia/Sydney", -660, "en-AU", "AU"),
                ("Australia/Melbourne", -660, "en-AU", "AU"),
            ],
            "JP": [("Asia/Tokyo", -540, "ja-JP", "JP")],
            "CN": [("Asia/Shanghai", -480, "zh-CN", "CN")],
            "KR": [("Asia/Seoul", -540, "ko-KR", "KR")],
            "SG": [("Asia/Singapore", -480, "en-SG", "SG")],
            "BR": [("America/Sao_Paulo", 180, "pt-BR", "BR")],
            "RU": [("Europe/Moscow", -180, "ru-RU", "RU")],
        }
        return self._rng.choice(country_timezones.get(country.upper(), [("Europe/Moscow", -180, "ru-RU", "RU")]))
    
    def _create_fingerprint(self, browser_type: BrowserType, os_type: OSType, 
                            timezone_info: tuple, browser_index: int) -> FingerprintConfig:
        """Create a fingerprint configuration with maximum entropy."""
        timezone, tz_offset, language, region = timezone_info
        languages = self.LANGUAGE_SETS.get(language, ["en-US", "en"])
        
        # Screen resolution
        screen_width, screen_height = self._rng.choice(self.SCREEN_RESOLUTIONS)
        viewport_width, viewport_height = self._rng.choice(self.VIEWPORT_SIZES)
        
        # Ensure viewport doesn't exceed screen
        viewport_width = min(viewport_width, screen_width - 100)
        viewport_height = min(viewport_height, screen_height - 100)
        
        # Available screen (minus taskbar/dock)
        avail_height = screen_height - self._rng.randint(30, 80)
        avail_width = screen_width
        
        # Browser version
        if browser_type == BrowserType.EDGE:
            version = self._rng.choice(self.EDGE_VERSIONS)
        elif browser_type == BrowserType.FIREFOX:
            version = self._rng.choice(self.FIREFOX_VERSIONS)
        else:
            version = self._rng.choice(self.CHROME_VERSIONS)
        
        # Hardware
        hw_concurrency = self._rng.choice(self.HARDWARE_CONCURRENCY)
        device_mem = self._rng.choice(self.DEVICE_MEMORY)
        
        # CPU cores
        if hw_concurrency <= 4:
            phys_cores = hw_concurrency
        elif hw_concurrency <= 8:
            phys_cores = hw_concurrency // 2
        else:
            phys_cores = hw_concurrency // 2
        
        cpu_model = self._rng.choice(self.CPU_MODELS.get(os_type, self.CPU_MODELS[OSType.WINDOWS]))
        
        # GPU selection - Apple GPUs only on macOS
        if os_type == OSType.MACOS:
            gpu_vendor = self._rng.choice(["NVIDIA", "AMD", "Intel", "Apple"])
        else:
            gpu_vendor = self._rng.choice(["NVIDIA", "AMD", "Intel"])
        
        if os_type == OSType.MACOS and gpu_vendor == "Apple":
            gpu_renderer = self._rng.choice(GPU_DATABASE["Apple"]["macos"])
        else:
            # Get the OS-specific GPU list, fallback to windows
            os_gpus = GPU_DATABASE[gpu_vendor].get(os_type.value)
            if not os_gpus:
                os_gpus = GPU_DATABASE[gpu_vendor].get("windows", [])
            if not os_gpus:
                # Ultimate fallback
                os_gpus = ["Generic GPU"]
            gpu_renderer = self._rng.choice(os_gpus)
        
        # Map GPU vendor to WebGL vendor string
        webgl_vendor_map = {
            "NVIDIA": "Google Inc. (NVIDIA)",
            "AMD": "Google Inc. (AMD)",
            "Intel": "Google Inc. (Intel)",
            "Apple": "Apple Inc.",
        }
        
        # WebGL renderer string
        if os_type == OSType.WINDOWS:
            webgl_renderer = f"ANGLE ({gpu_vendor}, {gpu_renderer} Direct3D11 vs_5_0 ps_5_0, D3D11)"
        elif os_type == OSType.MACOS:
            webgl_renderer = f"ANGLE ({gpu_vendor}, {gpu_renderer} OpenGL, D3D11)"
        else:
            webgl_renderer = f"ANGLE ({gpu_vendor}, {gpu_renderer} OpenGL 4.6, D3D11)"
        
        # VRAM based on GPU tier
        gpu_vram_map = {
            "RTX 4090": 24576, "RTX 4080": 16384, "RTX 4070": 12288,
            "RTX 3090": 24576, "RTX 3080": 10240, "RTX 3070": 8192,
            "RTX 3060": 8192, "RTX 2080": 8192, "RTX 2070": 8192,
            "RTX 2060": 6144, "GTX 1660": 6144, "GTX 1650": 4096,
            "RX 7900": 24576, "RX 7800": 16384, "RX 7700": 12288,
            "RX 6900": 16384, "RX 6800": 16384, "RX 6700": 12288,
            "RX 6600": 8192, "RX 580": 8192, "RX 570": 4096,
            "UHD 770": 512, "UHD 730": 512, "UHD 630": 512,
            "Iris Xe": 1024, "M1": 8192, "M2": 8192, "M3": 8192,
        }
        
        gpu_vram = 8192
        for key, val in gpu_vram_map.items():
            if key in gpu_renderer:
                gpu_vram = val
                break
        
        # Battery (desktop usually charging)
        is_laptop = self._rng.random() < 0.3
        battery_charging = not is_laptop or self._rng.random() > 0.2
        battery_level = self._rng.uniform(0.5, 1.0) if not battery_charging else 1.0
        
        # Connection
        connection_types = ["ethernet", "wifi", "cellular"]
        connection_type = self._rng.choice(connection_types)
        if connection_type == "ethernet":
            downlink = self._rng.uniform(50, 1000)
            rtt = self._rng.randint(1, 20)
        elif connection_type == "wifi":
            downlink = self._rng.uniform(10, 500)
            rtt = self._rng.randint(10, 50)
        else:
            downlink = self._rng.uniform(5, 100)
            rtt = self._rng.randint(30, 150)
        
        # Pixel ratio
        pixel_ratios = [1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0]
        screen_pixel_ratio = self._rng.choice(pixel_ratios)
        
        # Touch points (mostly 0 for desktop)
        max_touch_points = 0
        if os_type != OSType.LINUX and self._rng.random() < 0.05:
            max_touch_points = self._rng.randint(1, 10)
        
        # Canvas noise (unique per browser)
        canvas_noise = self._rng.uniform(0.0005, 0.002)
        canvas_noise_seed = self._rng.randint(1, 2**31 - 1)
        
        # Audio fingerprint
        audio_fp = self._rng.uniform(0.00005, 0.0003)
        
        # Performance timing offset
        perf_offset = self._rng.randint(-50, 50)
        
        # Driver version
        driver_versions = {
            "NVIDIA": ["31.0.15.2849", "31.0.15.2845", "31.0.15.2841", "31.0.15.2837"],
            "AMD": ["23.10.01.01", "23.9.1", "23.8.2", "23.7.1"],
            "Intel": ["31.0.101.4953", "31.0.101.4951", "31.0.101.4949"],
            "Apple": ["14.2.1", "14.2", "14.1.2", "14.1.1"],
        }
        gpu_driver_version = self._rng.choice(driver_versions.get(gpu_vendor, driver_versions["NVIDIA"]))
        
        # Build ID
        build_id = f"{self._rng.randint(20230101, 20241231)}"
        
        # OS build
        os_builds = {
            OSType.WINDOWS: [".19045", ".22631", ".26100"],
            OSType.MACOS: ["_14_2_1", "_13_6_1", "_12_7_1"],
            OSType.LINUX: ["", "-generic", "-server"],
        }
        os_build = self._rng.choice(os_builds.get(os_type, [""]))
        
        # Screen orientation
        orientations = ["landscape-primary", "landscape-secondary"]
        screen_orientation = self._rng.choice(orientations)
        
        # Proper OS versions
        os_versions = {
            OSType.WINDOWS: ["10.0.19045", "10.0.22631", "10.0.26100"],
            OSType.MACOS: ["10_15_7", "11_7_10", "12_7_1", "13_6_1", "14_2_1", "14_3_1"],
            OSType.LINUX: ["5.15.0", "6.1.0", "6.5.0", "6.8.0"],
        }
        proper_os_version = self._rng.choice(os_versions.get(os_type, ["10.0"]))
        
        return FingerprintConfig(
            browser_type=browser_type,
            browser_version=version,
            browser_build_id=build_id,
            os_type=os_type,
            os_version=proper_os_version,
            platform="Win32" if os_type == OSType.WINDOWS else ("MacIntel" if os_type == OSType.MACOS else "Linux x86_64"),
            os_build=os_build,
            screen_width=screen_width,
            screen_height=screen_height,
            screen_color_depth=24,
            screen_pixel_ratio=screen_pixel_ratio,
            viewport_width=viewport_width,
            viewport_height=viewport_height,
            screen_orientation=screen_orientation,
            screen_avail_width=avail_width,
            screen_avail_height=avail_height,
            hardware_concurrency=hw_concurrency,
            device_memory=device_mem,
            max_touch_points=max_touch_points,
            cpu_architecture="x86_64" if os_type != OSType.MACOS or self._rng.random() < 0.3 else "arm",
            cpu_cores_physical=phys_cores,
            cpu_cores_logical=hw_concurrency,
            cpu_brand=cpu_model,
            gpu_vendor=gpu_vendor,
            gpu_renderer=gpu_renderer,
            gpu_driver_version=gpu_driver_version,
            gpu_vram=gpu_vram,
            language=language,
            languages=languages,
            timezone=timezone,
            timezone_offset=tz_offset,
            region=region,
            webgl_vendor=webgl_vendor_map.get(gpu_vendor, "Google Inc."),
            webgl_renderer=webgl_renderer,
            canvas_noise=canvas_noise,
            canvas_noise_seed=canvas_noise_seed,
            audio_context_fingerprint=audio_fp,
            audio_sample_rate=48000.0,
            audio_channel_count=2,
            audio_output_latency=0.01,
            battery_charging=battery_charging,
            battery_level=battery_level,
            battery_charging_time=0.0 if battery_charging else self._rng.uniform(1000, 3600),
            battery_discharging_time=float('inf') if battery_charging else self._rng.uniform(3600, 14400),
            connection_type=connection_type,
            connection_downlink=downlink,
            connection_downlink_max=downlink * 2,
            connection_rtt=rtt,
            connection_effective_type="4g" if downlink > 10 else "3g",
            connection_save_data=self._rng.random() < 0.1,
            webrtc_ip_handling="disable_non_proxied_udp",
            webrtc_prevent_leak=True,
            performance_timing_offset=perf_offset,
        )


# Global generator instance
_global_generator: Optional[FingerprintGenerator] = None


def get_fingerprint_generator() -> FingerprintGenerator:
    """Get or create the global fingerprint generator."""
    global _global_generator
    if _global_generator is None:
        _global_generator = FingerprintGenerator()
    return _global_generator


def generate_fingerprint(browser_index: int, proxy_country: str = "US") -> FingerprintConfig:
    """Generate a unique fingerprint for a browser."""
    return get_fingerprint_generator().generate(browser_index, proxy_country)


def generate_all_fingerprints(browser_count: int, proxy_countries: List[str]) -> List[FingerprintConfig]:
    """Generate unique fingerprints for all browsers."""
    generator = get_fingerprint_generator()
    fingerprints = []
    for i in range(browser_count):
        country = proxy_countries[i % len(proxy_countries)] if proxy_countries else "US"
        fingerprints.append(generator.generate(i, country))
    return fingerprints


if __name__ == '__main__':
    # Test
    fps = generate_all_fingerprints(5, ["US", "GB", "DE", "FR", "NL"])
    for i, fp in enumerate(fps):
        print(f"Browser {i+1}: {fp.browser_type.value} {fp.browser_version} on {fp.os_type.value}")
        print(f"  UA: {fp.user_agent[:80]}...")
        print(f"  Screen: {fp.screen_width}x{fp.screen_height}, Viewport: {fp.viewport_width}x{fp.viewport_height}")
        print(f"  HW: {fp.hardware_concurrency} cores, {fp.device_memory}GB RAM")
        print(f"  CPU: {fp.cpu_brand}")
        print(f"  GPU: {fp.gpu_vendor} {fp.gpu_renderer} ({fp.gpu_vram}MB VRAM)")
        print(f"  TZ: {fp.timezone} ({fp.language})")
        print(f"  WebGL: {fp.webgl_vendor} / {fp.webgl_renderer[:60]}...")
        print(f"  Canvas noise: {fp.canvas_noise:.6f} (seed: {fp.canvas_noise_seed})")
        print(f"  Audio FP: {fp.audio_context_fingerprint:.6f}")
        print(f"  Client hints: {len(fp.client_hints)} headers")
        print(f"  Fonts: {len(fp.fonts)}")
        print(f"  Media devices: {len(fp.media_devices)}")
        print()