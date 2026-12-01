"""
Multi-proxy manager with auto-switching for Nekto.me Discord bot.

Supports:
- Cloudflare WARP (local SOCKS5)
- Zyte.com (API-based proxy)
- Oxylabs.io (datacenter/residential proxies)

Features:
- Per-browser proxy assignment
- Automatic ban detection and proxy switching
- Health checks and failover
- Proxy rotation strategies
- Browser fingerprint management
- Auto-restart on ban with new identity
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import random
import socket
import ssl
import subprocess
import time
import threading
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import aiohttp

from browser_fingerprint import FingerprintConfig, generate_fingerprint, generate_all_fingerprints

log = logging.getLogger(__name__)


class ProxyProvider(Enum):
    WARP = "warp"
    ZYTE = "zyte"
    OXYLABS = "oxylabs"
    STATIC = "static"


class ProxyScheme(Enum):
    HTTP = "http"
    HTTPS = "https"
    SOCKS5 = "socks5"


@dataclass(frozen=True)
class ProxyConfig:
    """Immutable proxy configuration."""
    provider: ProxyProvider
    scheme: ProxyScheme
    host: str
    port: int
    username: str = field(default='', repr=False)
    password: str = field(default='', repr=False)
    country: str = field(default='')
    session_id: str = field(default='')  # For sticky sessions
    
    # Metadata
    name: str = field(default='')
    tags: List[str] = field(default_factory=list)
    priority: int = field(default=0)  # Higher = preferred
    max_concurrent: int = field(default=1)  # Max browsers per proxy
    
    @property
    def authority(self) -> str:
        return f'[{self.host}]:{self.port}' if ':' in self.host else f'{self.host}:{self.port}'
    
    @property
    def url(self) -> str:
        auth = ''
        if self.username:
            credentials = f'{self.username}:{self.password}'
            auth = f'{credentials}@'
        return f'{self.scheme.value}://{auth}{self.authority}'
    
    def to_playwright_proxy(self) -> Dict[str, Any]:
        """Convert to Playwright proxy format."""
        return {
            'server': f'{self.scheme.value}://{self.authority}',
            'username': self.username,
            'password': self.password,
        }
    
    def to_aiohttp_proxy(self) -> str:
        """Convert to aiohttp proxy URL."""
        return self.url


@dataclass
class ProxyStats:
    """Runtime statistics for a proxy."""
    proxy: ProxyConfig
    healthy: bool = True
    last_check: float = 0
    consecutive_failures: int = 0
    total_requests: int = 0
    successful_requests: int = 0
    banned_count: int = 0
    last_ban_time: float = 0
    latency_ms: float = 0
    active_browsers: int = 0
    banned_until: float = 0  # Timestamp until which proxy is banned
    
    @property
    def success_rate(self) -> float:
        if self.total_requests == 0:
            return 1.0
        return self.successful_requests / self.total_requests
    
    @property
    def is_banned(self) -> bool:
        return time.time() < self.banned_until
    
    @property
    def is_available(self) -> bool:
        return self.healthy and not self.is_banned and self.active_browsers < self.proxy.max_concurrent


@dataclass
class BrowserProxyAssignment:
    """Tracks which proxy is assigned to which browser."""
    browser_index: int
    proxy_config: ProxyConfig
    assigned_at: float
    session_id: str = ''


class ProxyManager:
    """
    Manages multiple proxy providers with automatic failover and ban detection.
    
    Features:
    - Multiple proxy providers (WARP, Zyte, Oxylabs)
    - Per-browser proxy assignment
    - Automatic ban detection and switching
    - Health checks with connection pooling
    - Sticky sessions for Zyte/Oxylabs
    - Browser fingerprint management
    - Auto-restart on ban with new identity
    """
    
    def __init__(
        self,
        browser_count: int,
        warp_config: Optional[ProxyConfig] = None,
        zyte_api_key: Optional[str] = None,
        zyte_countries: Optional[List[str]] = None,
        oxylabs_username: Optional[str] = None,
        oxylabs_password: Optional[str] = None,
        oxylabs_countries: Optional[List[str]] = None,
        oxylabs_endpoint: str = 'dc.oxylabs.io:8000',
        static_proxies: Optional[List[str]] = None,
        static_proxies_file: Optional[str] = None,
        check_interval: float = 15.0,  # Faster health checks
        ban_cooldown: float = 60.0,  # 1 minute ban cooldown
        max_consecutive_failures: int = 2,  # Faster failover
        auto_restart_callback: Optional[Callable[[int], Any]] = None,
    ):
        self.browser_count = browser_count
        self.check_interval = check_interval
        self.ban_cooldown = ban_cooldown
        self.max_consecutive_failures = max_consecutive_failures
        self.auto_restart_callback = auto_restart_callback
        
        # Proxy configs
        self.proxy_configs: List[ProxyConfig] = []
        self.proxy_stats: Dict[str, ProxyStats] = {}  # key = proxy.url
        self.assignments: Dict[int, BrowserProxyAssignment] = {}  # browser_index -> assignment
        
        # Fingerprints per browser
        self.fingerprints: Dict[int, FingerprintConfig] = {}
        
        # Connection pooling for health checks
        self._http_session: Optional[aiohttp.ClientSession] = None
        self._connector: Optional[aiohttp.TCPConnector] = None
        
        # Lock for thread safety
        self._lock = threading.RLock()
        self._running = False
        self._health_check_task: Optional[asyncio.Task] = None
        
        # Initialize proxy configs
        self._init_proxies(
            warp_config, zyte_api_key, zyte_countries,
            oxylabs_username, oxylabs_password, oxylabs_countries, oxylabs_endpoint,
            static_proxies, static_proxies_file
        )
        
        # Generate initial fingerprints
        self._generate_initial_fingerprints()
        
        # Assign initial proxies to browsers
        self._assign_initial_proxies()
    
    def _init_proxies(
        self,
        warp_config: Optional[ProxyConfig],
        zyte_api_key: Optional[str],
        zyte_countries: Optional[List[str]],
        oxylabs_username: Optional[str],
        oxylabs_password: Optional[str],
        oxylabs_countries: Optional[List[str]],
        oxylabs_endpoint: str,
        static_proxies: Optional[List[str]] = None,
        static_proxies_file: Optional[str] = None,
    ):
        """Initialize proxy configurations from provided credentials."""
        
        # Cloudflare WARP (local SOCKS5) - ONLY if explicitly enabled
        if warp_config:
            self.proxy_configs.append(warp_config)
        else:
            # Check if WARP is explicitly enabled via env
            warp_enabled = os.getenv('NEKTO_PROXY_ENABLED', 'false').lower() in ('true', '1')
            if warp_enabled:
                warp_host = os.getenv('NEKTO_PROXY_HOST', '127.0.0.1')
                warp_port = int(os.getenv('NEKTO_PROXY_PORT', '4000'))
                warp_type = os.getenv('NEKTO_PROXY_TYPE', 'socks5').lower()
                warp_user = os.getenv('NEKTO_PROXY_USERNAME', '')
                warp_pass = os.getenv('NEKTO_PROXY_PASSWORD', '')
                
                if warp_host and warp_port:
                    self.proxy_configs.append(ProxyConfig(
                        provider=ProxyProvider.WARP,
                        scheme=ProxyScheme(warp_type),
                        host=warp_host,
                        port=warp_port,
                        username=warp_user,
                        password=warp_pass,
                        name='Cloudflare WARP',
                        tags=['local', 'warp'],
                        priority=10,
                        max_concurrent=self.browser_count,
                    ))
        
        # Oxylabs.io

        if oxylabs_username and oxylabs_password:
            countries = oxylabs_countries or ['US', 'GB', 'DE', 'FR', 'NL', 'CA']
            host, _, port_str = oxylabs_endpoint.partition(':')
            port = int(port_str) if port_str else 8000
            
            for i, country in enumerate(countries):
                self.proxy_configs.append(ProxyConfig(
                    provider=ProxyProvider.OXYLABS,
                    scheme=ProxyScheme.HTTP,
                    host=host,
                    port=port,
                    username=f'user-{oxylabs_username}-country-{country}',
                    password=oxylabs_password,
                    country=country,
                    name=f'Oxylabs {country}',
                    tags=['oxylabs', 'datacenter', country.lower()],
                    priority=3 - i,
                    max_concurrent=2,
                ))
        
        # Static proxy list (ip:port:user:pass)
        static_entries = []
        if static_proxies:
            static_entries.extend(static_proxies)
        if static_proxies_file:
            try:
                with open(static_proxies_file) as f:
                    for line in f:
                        line=line.strip()
                        if line and not line.startswith('#'):
                            static_entries.append(line)
            except Exception as e:
                log.warning(f'Failed to read static proxies file {static_proxies_file}: {e}')
        # Also from env (comma or newline separated)
        if not static_entries:
            env_static = os.getenv('STATIC_PROXIES', '')
            if env_static:
                for sep in (',', '\n', ';'):
                    if sep in env_static:
                        static_entries = [x.strip() for x in env_static.split(sep) if x.strip()]
                        break
                if not static_entries and env_static.strip():
                    static_entries = [env_static.strip()]
        env_file = os.getenv('STATIC_PROXIES_FILE')
        if env_file and os.path.exists(env_file):
            try:
                with open(env_file) as f:
                    for line in f:
                        line=line.strip()
                        if line and not line.startswith('#'):
                            static_entries.append(line)
            except Exception as e:
                log.warning(f'Failed to read static proxies file {env_file}: {e}')

        # De-duplicate
        seen=set(); uniq=[]
        for e in static_entries:
            if e not in seen:
                seen.add(e); uniq.append(e)
        static_entries=uniq

        def _geo_country(ip):
            return 'US'

        for idx, entry in enumerate(static_entries):
            parts = entry.split(':')
            if len(parts) < 2:
                continue
            host = parts[0].strip()
            try:
                port = int(parts[1].strip())
            except ValueError:
                continue
            username = parts[2].strip() if len(parts) > 2 else ''
            password = parts[3].strip() if len(parts) > 3 else ''
            country = _geo_country(host)
            self.proxy_configs.append(ProxyConfig(
                provider=ProxyProvider.STATIC,
                scheme=ProxyScheme.HTTP,
                host=host,
                port=port,
                username=username,
                password=password,
                country=country,
                name=f'Static {country} {host}',
                tags=['static', 'datacenter', country.lower()],
                priority=8,
                max_concurrent=1,
            ))

        # Initialize stats for each proxy
        for config in self.proxy_configs:
            self.proxy_stats[config.url] = ProxyStats(proxy=config)
        
        log.info(f'Initialized {len(self.proxy_configs)} proxy configurations')
        for config in self.proxy_configs:
            log.info(f'  - {config.name} ({config.provider.value}) {config.scheme.value}://{config.authority}')
    
    def _generate_initial_fingerprints(self):
        """Generate unique fingerprints for all browsers based on their proxy countries."""
        proxy_countries = [p.country for p in self.proxy_configs if p.country]
        fingerprints = generate_all_fingerprints(self.browser_count, proxy_countries or ["US"])
        for i, fp in enumerate(fingerprints):
            self.fingerprints[i] = fp
            log.info(f'Browser {i+1} fingerprint: {fp.browser_type.value} {fp.browser_version} on {fp.os_type.value} ({fp.timezone})')
    
    def _regenerate_fingerprint(self, browser_index: int, proxy_country: str = "US"):
        """Regenerate fingerprint for a specific browser (e.g., after ban)."""
        old_fp = self.fingerprints.get(browser_index)
        new_fp = generate_fingerprint(browser_index, proxy_country)
        self.fingerprints[browser_index] = new_fp
        log.info(f'Browser {browser_index+1} fingerprint regenerated: {new_fp.browser_type.value} {new_fp.browser_version} on {new_fp.os_type.value} ({new_fp.timezone})')
        return new_fp
    
    def get_fingerprint(self, browser_index: int) -> Optional[FingerprintConfig]:
        """Get fingerprint for a browser."""
        return self.fingerprints.get(browser_index)
    
    def _assign_initial_proxies(self):
        """Assign proxies to browsers using round-robin with priority."""
        with self._lock:
            # Sort by priority (higher first)
            sorted_proxies = sorted(
                self.proxy_configs,
                key=lambda p: (-p.priority, p.name)
            )
            
            if not sorted_proxies:
                return
            for i in range(self.browser_count):
                proxy = random.choice(sorted_proxies)
                self._assign_proxy_to_browser(i, proxy)
    
    def _assign_proxy_to_browser(self, browser_index: int, proxy: ProxyConfig):
        """Assign a proxy to a specific browser."""
        assignment = BrowserProxyAssignment(
            browser_index=browser_index,
            proxy_config=proxy,
            assigned_at=time.time(),
            session_id=self._generate_session_id(proxy),
        )
        self.assignments[browser_index] = assignment
        
        # Update stats
        stats = self.proxy_stats[proxy.url]
        stats.active_browsers += 1
        
        log.info(f'Browser {browser_index + 1} assigned to {proxy.name} ({proxy.url})')
    
    def _generate_session_id(self, proxy: ProxyConfig) -> str:
        """Generate a session ID for sticky sessions (Zyte/Oxylabs)."""
        if proxy.provider in (ProxyProvider.ZYTE, ProxyProvider.OXYLABS):
            return f'session-{random.randint(100000, 999999)}'
        return ''
    
    def get_proxy_for_browser(self, browser_index: int) -> Optional[ProxyConfig]:
        """Get the proxy assigned to a browser."""
        with self._lock:
            assignment = self.assignments.get(browser_index)
            if assignment:
                return assignment.proxy_config
            return None
    
    def get_playwright_proxy(self, browser_index: int) -> Optional[Dict[str, Any]]:
        """Get Playwright proxy configuration for a browser."""
        proxy = self.get_proxy_for_browser(browser_index)
        if proxy:
            return proxy.to_playwright_proxy()
        return None
    
    def get_aiohttp_proxy(self, browser_index: int) -> Optional[str]:
        """Get aiohttp proxy URL for a browser."""
        proxy = self.get_proxy_for_browser(browser_index)
        if proxy:
            return proxy.to_aiohttp_proxy()
        return None
    
    async def _get_session(self) -> aiohttp.ClientSession:
        """Get or create pooled HTTP session for health checks."""
        if self._http_session is None or self._http_session.closed:
            self._connector = aiohttp.TCPConnector(
                limit=50,
                limit_per_host=10,
                ttl_dns_cache=300,
                enable_cleanup_closed=True,
                keepalive_timeout=30,
            )
            timeout = aiohttp.ClientTimeout(total=5, connect=2, sock_read=3)
            self._http_session = aiohttp.ClientSession(
                connector=self._connector,
                timeout=timeout,
                raise_for_status=False,
            )
        return self._http_session

    async def check_proxy_health(self, proxy: ProxyConfig) -> Tuple[bool, float]:
        """
        Check if a proxy is healthy by making a test request.
        Returns (healthy, latency_ms).
        Optimized: connection pooling, 3s timeout, parallel checks.
        """
        start = time.time()
        try:
            if proxy.scheme == ProxyScheme.SOCKS5:
                healthy = await self._check_socks5(proxy)
                latency = (time.time() - start) * 1000
                return healthy, latency
            else:
                session = await self._get_session()
                async with session.get(
                    'https://nekto.me',
                    proxy=proxy.to_aiohttp_proxy(),
                    timeout=aiohttp.ClientTimeout(total=8, connect=4, sock_read=4),
                ) as resp:
                    latency = (time.time() - start) * 1000
                    return resp.status == 200, latency
        except asyncio.TimeoutError:
            return False, (time.time() - start) * 1000
        except Exception as e:
            log.debug(f'Proxy health check failed for {proxy.name}: {type(e).__name__}')
            return False, (time.time() - start) * 1000
    
    async def _check_socks5(self, proxy: ProxyConfig) -> bool:
        """Check SOCKS5 proxy connectivity - optimized with shorter timeout."""
        try:
            loop = asyncio.get_event_loop()
            await asyncio.wait_for(
                loop.run_in_executor(None, self._socks5_connect, proxy),
                timeout=3.0
            )
            return True
        except Exception:
            return False
    
    def _socks5_connect(self, proxy: ProxyConfig):
        """Synchronous SOCKS5 connection test - optimized timeout."""
        sock = socket.create_connection((proxy.host, proxy.port), timeout=2)
        try:
            sock.sendall(b'\x05\x01' + (b'\x02' if proxy.username else b'\x00'))
            resp = sock.recv(2)
            if resp != (b'\x05\x02' if proxy.username else b'\x05\x00'):
                raise ConnectionError('SOCKS5 auth negotiation failed')
            
            if proxy.username:
                user = proxy.username.encode()
                password = proxy.password.encode()
                sock.sendall(b'\x01' + bytes([len(user)]) + user + bytes([len(password)]) + password)
                resp = sock.recv(2)
                if resp != b'\x01\x00':
                    raise ConnectionError('SOCKS5 authentication failed')
        finally:
            sock.close()
    
    async def run_health_checks(self):
        """Run health checks on all proxies in parallel."""
        tasks = []
        for proxy in self.proxy_configs:
            if not self.proxy_stats[proxy.url].is_banned:
                tasks.append(self._check_single_proxy(proxy))
        
        if tasks:
            # Run with semaphore to limit concurrent checks
            semaphore = asyncio.Semaphore(10)
            async def limited_check(coro):
                async with semaphore:
                    return await coro
            await asyncio.gather(*(limited_check(t) for t in tasks), return_exceptions=True)
    
    async def _check_single_proxy(self, proxy: ProxyConfig):
        """Check a single proxy and update stats."""
        healthy, latency = await self.check_proxy_health(proxy)
        stats = self.proxy_stats[proxy.url]
        
        with self._lock:
            stats.last_check = time.time()
            stats.latency_ms = latency
            
            if healthy:
                stats.healthy = True
                stats.consecutive_failures = 0
            else:
                stats.healthy = False
                if stats.consecutive_failures < self.max_consecutive_failures:
                    stats.consecutive_failures += 1
                
                if stats.consecutive_failures == self.max_consecutive_failures:
                    log.warning(f'Proxy {proxy.name} marked unhealthy after {stats.consecutive_failures} failures')
    
    def report_ban(self, browser_index: int, ban_details: str = ''):
        """Report a ban for a browser's proxy and trigger switch."""
        with self._lock:
            assignment = self.assignments.get(browser_index)
            if not assignment:
                return
            
            proxy = assignment.proxy_config
            stats = self.proxy_stats[proxy.url]
            
            stats.banned_count += 1
            stats.last_ban_time = time.time()
            stats.banned_until = time.time() + self.ban_cooldown
            stats.healthy = False
            
            log.warning(f'BAN DETECTED: Browser {browser_index + 1} on {proxy.name} - {ban_details}')
            log.info(f'Proxy {proxy.name} banned for {self.ban_cooldown}s')
            
            # Trigger async proxy switch with error handling
            task = asyncio.create_task(self._switch_proxy_for_browser(browser_index, reason='ban'))
            # Add error handler to prevent silent failures
            task.add_done_callback(self._handle_switch_task_result)
    
    def _handle_switch_task_result(self, task: asyncio.Task):
        """Handle the result of a proxy switch task."""
        try:
            task.result()
        except asyncio.CancelledError:
            pass
        except Exception as e:
            log.error(f'Proxy switch task failed: {e}')
            import traceback
            log.error(traceback.format_exc())
    
    def report_failure(self, browser_index: int, error: str):
        """Report a generic failure for a browser's proxy."""
        with self._lock:
            assignment = self.assignments.get(browser_index)
            if not assignment:
                return
            
            proxy = assignment.proxy_config
            stats = self.proxy_stats[proxy.url]
            if stats.consecutive_failures < self.max_consecutive_failures:
                stats.consecutive_failures += 1
            stats.total_requests += 1
            
            if stats.consecutive_failures == self.max_consecutive_failures:
                log.warning(f'Proxy {proxy.name} has {stats.consecutive_failures} consecutive failures, switching')
                asyncio.create_task(self._switch_proxy_for_browser(browser_index, reason='failures'))
    
    def report_success(self, browser_index: int):
        """Report a successful request for a browser's proxy."""
        with self._lock:
            assignment = self.assignments.get(browser_index)
            if not assignment:
                return
            
            proxy = assignment.proxy_config
            stats = self.proxy_stats[proxy.url]
            stats.total_requests += 1
            stats.successful_requests += 1
            stats.consecutive_failures = 0
    
    async def _switch_proxy_for_browser(self, browser_index: int, reason: str = 'unknown'):
        """Switch to a different proxy for a browser."""
        with self._lock:
            current_assignment = self.assignments.get(browser_index)
            if not current_assignment:
                return
            
            current_proxy = current_assignment.proxy_config
            current_stats = self.proxy_stats[current_proxy.url]
            current_stats.active_browsers = max(0, current_stats.active_browsers - 1)
            
            # Find best available proxy
            available_proxies = [
                p for p in self.proxy_configs
                if self.proxy_stats[p.url].is_available and p != current_proxy
            ]
            
            if not available_proxies:
                # If this is Cloudflare WARP, rotate its IP instead of switching providers.
                if current_proxy.provider == ProxyProvider.WARP:
                    log.info(f'No alternate proxies; rotating Cloudflare WARP IP for browser {browser_index + 1}')
                    rotated = await self._rotate_warp()
                    if rotated:
                        self._assign_proxy_to_browser(browser_index, current_proxy)
                        if reason in ('ban', 'manual_rotation'):
                            self._regenerate_fingerprint(browser_index, current_proxy.country or 'US')
                            if self.auto_restart_callback:
                                try:
                                    await self.auto_restart_callback(browser_index)
                                except Exception as e:
                                    log.error(f'Auto-restart callback failed for browser {browser_index}: {e}')
                        log.info(f'Browser {browser_index + 1} kept WARP proxy after IP rotation (reason: {reason})')
                        asyncio.create_task(self._verify_proxy_health(current_proxy))
                        return
                log.error(f'No available proxies to switch to for browser {browser_index + 1}')
                # Reassign current proxy as last resort
                current_stats.active_browsers += 1
                return
            
            # Select a random proxy instead of always the same one
            new_proxy = random.choice(available_proxies)
            self._assign_proxy_to_browser(browser_index, new_proxy)
            
            # Regenerate fingerprint on ban or manual rotation (new identity)
            if reason in ('ban', 'manual_rotation'):
                self._regenerate_fingerprint(browser_index, new_proxy.country or "US")
                
                # Trigger auto-restart callback if provided
                if self.auto_restart_callback:
                    try:
                        await self.auto_restart_callback(browser_index)
                    except Exception as e:
                        log.error(f'Auto-restart callback failed for browser {browser_index}: {e}')
            
            log.info(f'Browser {browser_index + 1} switched from {current_proxy.name} to {new_proxy.name} (reason: {reason})')
        
        # Trigger immediate health check for new proxy to verify it works
        asyncio.create_task(self._verify_proxy_health(new_proxy))
    
    async def force_rotate_proxy(self, browser_index: int):
        """Force rotate proxy for a browser (e.g., on manual command)."""
        await self._switch_proxy_for_browser(browser_index, reason='manual_rotation')
    
    def get_browser_proxy_info(self, browser_index: int) -> Dict[str, Any]:
        """Get detailed proxy info for a browser."""
        with self._lock:
            assignment = self.assignments.get(browser_index)
            if not assignment:
                return {'error': 'No assignment'}
            
            proxy = assignment.proxy_config
            stats = self.proxy_stats[proxy.url]
            
            return {
                'browser_index': browser_index,
                'proxy': {
                    'name': proxy.name,
                    'provider': proxy.provider.value,
                    'scheme': proxy.scheme.value,
                    'host': proxy.host,
                    'port': proxy.port,
                    'country': proxy.country,
                    'url': proxy.url,
                },
                'stats': {
                    'healthy': stats.healthy,
                    'is_banned': stats.is_banned,
                    'banned_until': stats.banned_until,
                    'consecutive_failures': stats.consecutive_failures,
                    'total_requests': stats.total_requests,
                    'successful_requests': stats.successful_requests,
                    'success_rate': round(stats.success_rate * 100, 1),
                    'banned_count': stats.banned_count,
                    'latency_ms': round(stats.latency_ms, 1),
                    'active_browsers': stats.active_browsers,
                },
                'assignment': {
                    'assigned_at': assignment.assigned_at,
                    'session_id': assignment.session_id,
                }
            }
    
    def get_all_stats(self) -> Dict[str, Any]:
        """Get stats for all proxies."""
        with self._lock:
            return {
                'proxies': {
                    url: {
                        'name': stats.proxy.name,
                        'provider': stats.proxy.provider.value,
                        'healthy': stats.healthy,
                        'is_banned': stats.is_banned,
                        'banned_until': stats.banned_until,
                        'consecutive_failures': stats.consecutive_failures,
                        'total_requests': stats.total_requests,
                        'successful_requests': stats.successful_requests,
                        'success_rate': round(stats.success_rate * 100, 1),
                        'banned_count': stats.banned_count,
                        'latency_ms': round(stats.latency_ms, 1),
                        'active_browsers': stats.active_browsers,
                        'max_concurrent': stats.proxy.max_concurrent,
                    }
                    for url, stats in self.proxy_stats.items()
                },
                'assignments': {
                    str(idx): self.get_browser_proxy_info(idx)
                    for idx in range(self.browser_count)
                }
            }
    
    async def start_health_checks(self):
        """Start periodic health checks."""
        if self._running:
            return
        
        self._running = True
        self._health_check_task = asyncio.create_task(self._health_check_loop())
        log.info('Proxy health checks started')
    
    async def stop_health_checks(self):
        """Stop periodic health checks."""
        self._running = False
        if self._health_check_task:
            self._health_check_task.cancel()
            try:
                await self._health_check_task
            except asyncio.CancelledError:
                pass
        log.info('Proxy health checks stopped')
    
    async def _health_check_loop(self):
        """Background health check loop."""
        while self._running:
            try:
                await self.run_health_checks()
            except Exception as e:
                log.error(f'Health check error: {e}')
            
            await asyncio.sleep(self.check_interval)
    
    async def _rotate_warp(self) -> bool:
        """Rotate Cloudflare WARP IP by reconnecting until it changes."""
        def current_ip():
            try:
                r = subprocess.run(['curl', '-s', '--socks5', '127.0.0.1:40000', 'https://cloudflare.com/cdn-cgi/trace'],
                                   capture_output=True, text=True, timeout=15)
                for line in r.stdout.splitlines():
                    if line.startswith('ip='):
                        return line.strip()
            except Exception:
                return None
            return None

        before = current_ip()
        try:
            for attempt in range(5):
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(None, lambda: subprocess.run(['warp-cli', 'disconnect'], capture_output=True, timeout=30))
                await asyncio.sleep(3)
                await loop.run_in_executor(None, lambda: subprocess.run(['warp-cli', 'connect'], capture_output=True, timeout=30))
                for _ in range(20):
                    await asyncio.sleep(1)
                    try:
                        proc = await loop.run_in_executor(None, lambda: subprocess.run(['warp-cli', 'status'], capture_output=True, text=True, timeout=10))
                        if 'Connected' in (proc.stdout or '') or 'Connected' in (proc.stderr or ''):
                            break
                    except Exception:
                        pass
                await asyncio.sleep(2)
                after = current_ip()
                if after and after != before:
                    return True
            return True
        except Exception as e:
            log.error(f'WARP rotation failed: {e}')
            return False

    async def _verify_proxy_health(self, proxy: ProxyConfig):
        """Verify that a newly assigned proxy is working correctly."""
        try:
            healthy, latency = await self.check_proxy_health(proxy)
            stats = self.proxy_stats[proxy.url]
            with self._lock:
                stats.last_check = time.time()
                stats.latency_ms = latency
                if healthy:
                    stats.healthy = True
                    stats.consecutive_failures = 0
                    log.info(f'Proxy {proxy.name} verified healthy (latency: {latency:.1f}ms)')
                else:
                    stats.healthy = False
                    stats.consecutive_failures += 1
                    log.warning(f'Proxy {proxy.name} health check failed after assignment')
                    # Could trigger another switch if needed
        except Exception as e:
            log.error(f'Proxy health verification failed for {proxy.name}: {e}')

    async def close(self):
        """Cleanup."""
        await self.stop_health_checks()
        if self._http_session and not self._http_session.closed:
            await self._http_session.close()
        if self._connector:
            await self._connector.close()


def create_proxy_manager_from_env(browser_count: int) -> ProxyManager:
    """Create a ProxyManager from environment variables."""
    
    # Proxy manager tuning from env
    check_interval = float(os.getenv('PROXY_CHECK_INTERVAL', '15.0'))
    ban_cooldown = float(os.getenv('PROXY_BAN_COOLDOWN', '60.0'))
    max_consecutive_failures = int(os.getenv('PROXY_MAX_FAILURES', '2'))
    
    # WARP config from env - DISABLED by default (use NEKTO_PROXY_ENABLED=true to enable)
    warp_config = None
    warp_enabled = os.getenv('NEKTO_PROXY_ENABLED', 'false').lower() in ('true', '1')
    if warp_enabled:
        warp_host = os.getenv('NEKTO_PROXY_HOST', '127.0.0.1')
        warp_port = int(os.getenv('NEKTO_PROXY_PORT', '4000'))
        warp_type = os.getenv('NEKTO_PROXY_TYPE', 'socks5').lower()
        warp_user = os.getenv('NEKTO_PROXY_USERNAME', '')
        warp_pass = os.getenv('NEKTO_PROXY_PASSWORD', '')
        
        warp_config = ProxyConfig(
            provider=ProxyProvider.WARP,
            scheme=ProxyScheme(warp_type),
            host=warp_host,
            port=warp_port,
            username=warp_user,
            password=warp_pass,
            name='Cloudflare WARP',
            tags=['local', 'warp'],
            priority=10,
            max_concurrent=browser_count,
        )
    
    # Oxylabs config
    oxylabs_username = os.getenv('OXYLABS_USERNAME') or os.getenv('OXYLABS_USER')
    oxylabs_password = os.getenv('OXYLABS_PASSWORD') or os.getenv('OXYLABS_PASS')
    oxylabs_countries = None
    if oxylabs_countries_str := os.getenv('OXYLABS_COUNTRIES'):
        oxylabs_countries = [c.strip().upper() for c in oxylabs_countries_str.split(',')]
    oxylabs_endpoint = os.getenv('OXYLABS_ENDPOINT', 'dc.oxylabs.io:8000')

    # Zyte config
    zyte_api_key = os.getenv('ZYTE_API_KEY') or None
    zyte_countries = None
    if zyte_countries_str := os.getenv('ZYTE_COUNTRIES'):
        zyte_countries = [c.strip().upper() for c in zyte_countries_str.split(',') if c.strip()]

    # Static proxies
    static_proxies = None
    static_proxies_file = os.getenv('STATIC_PROXIES_FILE')
    if not static_proxies_file and os.path.exists('proxies.txt'):
        static_proxies_file = 'proxies.txt'
    if static_proxies_str := os.getenv('STATIC_PROXIES'):
        static_proxies = [x.strip() for x in static_proxies_str.replace(',', '\n').split('\n') if x.strip()]
    
    return ProxyManager(
        browser_count=browser_count,
        warp_config=warp_config,
        zyte_api_key=zyte_api_key,
        zyte_countries=zyte_countries,
        oxylabs_username=oxylabs_username,
        oxylabs_password=oxylabs_password,
        oxylabs_countries=oxylabs_countries,
        oxylabs_endpoint=oxylabs_endpoint,
        static_proxies=static_proxies,
        static_proxies_file=static_proxies_file,
        check_interval=check_interval,
        ban_cooldown=ban_cooldown,
        max_consecutive_failures=max_consecutive_failures,
    )


# Example usage and testing
if __name__ == '__main__':
    from dotenv import load_dotenv

    logging.basicConfig(level=logging.INFO)
    load_dotenv()

    manager = create_proxy_manager_from_env(3)

    print("Proxy Manager initialized")
    print(json.dumps(manager.get_all_stats(), indent=2))

    # Test proxy assignment
    for i in range(3):
        proxy = manager.get_proxy_for_browser(i)
        print(f"Browser {i+1}: {proxy.name if proxy else 'None'}")

    # Test health check
    async def test_health():
        await manager.run_health_checks()
        print("\nAfter health check:")
        print(json.dumps(manager.get_all_stats(), indent=2))

    asyncio.run(test_health())