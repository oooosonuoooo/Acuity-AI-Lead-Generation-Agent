"""Deterministic HTTP digital presence audit engine (robots-aware)."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from app.leads.normalization import extract_phones_from_text, is_official_website


@dataclass
class WebsiteProbeResult:
    url: str
    reachable: bool = False
    https_enabled: bool = False
    http_status_code: int | None = None
    response_time_ms: int | None = None
    mobile_responsive: bool | None = None
    online_menu_available: bool = False
    qr_menu_available: bool = False
    direct_online_ordering: bool = False
    table_reservation_available: bool = False
    payment_integration_visible: bool = False
    loyalty_programme_visible: bool = False
    enquiry_form_available: bool = False
    whatsapp_integration_visible: bool = False
    broken_links_count: int = 0
    extracted_phones: list[str] = field(default_factory=list)
    extracted_emails: list[str] = field(default_factory=list)
    whatsapp_links: list[str] = field(default_factory=list)
    title: str = ""
    findings: list[dict[str, Any]] = field(default_factory=list)
    robots_blocked: bool = False
    error: str | None = None


class DigitalAuditor:
    """Inspect publicly observable official websites deterministically with connection reuse."""

    def __init__(self, user_agent: str, timeout_seconds: int = 12, respect_robots: bool = True) -> None:
        self.user_agent = user_agent
        self.timeout_seconds = timeout_seconds
        self.respect_robots = respect_robots
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept-Language": "en-IN,en;q=0.9"})
        self._robots_cache: dict[str, RobotFileParser | None] = {}

    def _can_fetch(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parsed = urlparse(url)
        base = f"{parsed.scheme}://{parsed.netloc}"
        if base not in self._robots_cache:
            rp = RobotFileParser()
            robots_url = f"{base}/robots.txt"
            try:
                r = self.session.get(robots_url, timeout=min(5, self.timeout_seconds))
                if r.status_code == 200:
                    rp.parse(r.text.splitlines())
                    self._robots_cache[base] = rp
                else:
                    self._robots_cache[base] = None
            except Exception:
                self._robots_cache[base] = None
        rp_obj = self._robots_cache.get(base)
        if rp_obj is None:
            return True
        try:
            return rp_obj.can_fetch(self.user_agent, url)
        except Exception:
            return True

    def audit_restaurant(
        self,
        *,
        official_website: str | None,
        google_maps_url: str | None,
        zomato_url: str | None,
        swiggy_url: str | None,
        facebook_url: str | None,
        instagram_url: str | None,
    ) -> WebsiteProbeResult:
        """Perform HTTP probe if official website exists, and classify observable digital findings."""
        if not official_website or not is_official_website(official_website):
            res = WebsiteProbeResult(url=official_website or "")
            res.findings.append(
                {
                    "finding_category": "OBSERVED_ISSUE",
                    "observed_finding": "No dedicated official restaurant website found in public listings.",
                    "business_significance": "Guests searching directly rely on third-party delivery apps or directory snippets rather than an owned conversion channel.",
                    "recommended_improvement": "Launch a fast mobile-first restaurant website with live digital menu, WhatsApp enquiry, and direct ordering/reservation capture.",
                    "evidence_confidence": 0.85,
                }
            )
            if zomato_url or swiggy_url:
                res.findings.append(
                    {
                        "finding_category": "POTENTIAL_OPPORTUNITY",
                        "observed_finding": "Present on third-party delivery aggregator(s) without an independent direct-ordering website.",
                        "business_significance": "Repeat neighbourhood customers can be guided toward commission-free direct takeaway/delivery ordering.",
                        "recommended_improvement": "Add direct online ordering with UPI payment integration and QR menu links.",
                        "evidence_confidence": 0.80,
                    }
                )
            if not instagram_url and not facebook_url:
                res.findings.append(
                    {
                        "finding_category": "POTENTIAL_OPPORTUNITY",
                        "observed_finding": "No verified active Instagram or Facebook business profile linked.",
                        "business_significance": "Limited owned visual storytelling and local neighbourhood promotion.",
                        "recommended_improvement": "Establish branded Instagram/Facebook profiles and seasonal promotional creatives.",
                        "evidence_confidence": 0.70,
                    }
                )
            return res

        url = official_website.strip()
        if "://" not in url:
            url = "https://" + url

        res = WebsiteProbeResult(url=url, https_enabled=url.lower().startswith("https://"))
        if not self._can_fetch(url):
            res.robots_blocked = True
            res.findings.append(
                {
                    "finding_category": "NOT_TESTED",
                    "observed_finding": f"Automated crawl restricted by robots.txt on {url}.",
                    "business_significance": "Website automated audit skipped out of compliance with robots policy.",
                    "recommended_improvement": "Review site UX manually during sales consultation.",
                    "evidence_confidence": 0.90,
                }
            )
            return res

        t0 = time.monotonic()
        try:
            resp = self.session.get(url, timeout=self.timeout_seconds, allow_redirects=True)
            res.response_time_ms = int((time.monotonic() - t0) * 1000)
            res.http_status_code = resp.status_code
            res.url = resp.url
            res.https_enabled = resp.url.lower().startswith("https://")
            res.reachable = 200 <= resp.status_code < 400
        except Exception as exc:
            res.response_time_ms = int((time.monotonic() - t0) * 1000)
            res.error = str(exc)
            res.findings.append(
                {
                    "finding_category": "OBSERVED_ISSUE",
                    "observed_finding": f"Official website {url} failed to load ({type(exc).__name__}).",
                    "business_significance": "Prospective diners clicking the website link encounter an unreachable or broken storefront.",
                    "recommended_improvement": "Diagnose hosting/SSL availability or deploy a reliable mobile-responsive website.",
                    "evidence_confidence": 0.90,
                }
            )
            return res

        if not res.reachable:
            res.findings.append(
                {
                    "finding_category": "OBSERVED_ISSUE",
                    "observed_finding": f"Official website returned HTTP {res.http_status_code}.",
                    "business_significance": "Damages credibility and prevents menu/booking discovery.",
                    "recommended_improvement": "Restore or redesign the official restaurant website.",
                    "evidence_confidence": 0.95,
                }
            )
            return res

        html = resp.text[:250_000]
        soup = BeautifulSoup(html, "html.parser")
        res.title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
        viewport = soup.find("meta", attrs={"name": re.compile(r"viewport", re.I)})
        res.mobile_responsive = viewport is not None

        # Extract JSON-LD telephone/email before decomposing script tags
        jsonld_phones: list[str] = []
        for sc in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
            sc_txt = sc.string or ""
            jsonld_phones.extend(extract_phones_from_text(sc_txt))

        hrefs = [str(a.get("href") or "") for a in soup.find_all("a", href=True)]
        href_blob = " ".join(hrefs).lower()

        # Remove scripts/styles/svgs so regex phone extraction never hits JS/CSS/SVG numbers
        for tag in soup(["script", "style", "svg", "noscript"]):
            tag.decompose()
        text_lower = soup.get_text(" ", strip=True).lower()
        visible_text = soup.get_text(" ", strip=True)

        res.online_menu_available = any(k in text_lower or k in href_blob for k in ("menu", "dishes", "our food"))
        res.qr_menu_available = "qr menu" in text_lower or "scan menu" in text_lower
        res.direct_online_ordering = any(
            k in text_lower or k in href_blob
            for k in ("order online", "add to cart", "checkout", "direct order", "/order")
        )
        res.table_reservation_available = any(
            k in text_lower or k in href_blob
            for k in ("book a table", "reserve a table", "reservation", "table booking")
        )
        res.payment_integration_visible = any(
            k in html.lower() for k in ("razorpay", "paytm", "cashfree", "stripe", "upi", "payu")
        )
        res.loyalty_programme_visible = any(
            k in text_lower for k in ("loyalty", "rewards", "membership", "points")
        )
        res.enquiry_form_available = soup.find("form") is not None
        res.whatsapp_links = [
            h for h in hrefs if "wa.me/" in h.lower() or "api.whatsapp.com" in h.lower()
        ]
        res.whatsapp_integration_visible = bool(res.whatsapp_links) or ("whatsapp" in text_lower)

        # Extract public tel:, mailto:, JSON-LD, and visible-text phones
        tel_phones: list[str] = []
        for h in hrefs:
            low_h = h.lower()
            if low_h.startswith("mailto:"):
                email = h[7:].split("?")[0].strip()
                if "@" in email and email not in res.extracted_emails:
                    res.extracted_emails.append(email)
            elif low_h.startswith("tel:"):
                tel_phones.extend(extract_phones_from_text(h[4:]))
        combined_phones = tel_phones + jsonld_phones + extract_phones_from_text(visible_text)
        res.extracted_phones = list(dict.fromkeys(combined_phones))

        # Check up to 3 contact/outlet/branch subpages if homepage yielded no phone numbers
        base_host = (urlparse(res.url).hostname or "").lower()
        if not res.extracted_phones:
            contact_candidates: list[str] = []
            for a in soup.find_all("a", href=True):
                h = str(a.get("href") or "")
                lbl = a.get_text(" ", strip=True).lower()
                if any(k in h.lower() or k in lbl for k in ("contact", "outlet", "branch", "location", "sodepur", "reach")):
                    full_sub = urljoin(res.url, h)
                    if (urlparse(full_sub).hostname or "").lower() == base_host and full_sub not in contact_candidates:
                        contact_candidates.append(full_sub)
                if len(contact_candidates) >= 3:
                    break
            for sub_url in contact_candidates:
                if not self._can_fetch(sub_url):
                    continue
                try:
                    sr = self.session.get(sub_url, timeout=min(8, self.timeout_seconds), allow_redirects=True)
                    if sr.ok:
                        ssoup = BeautifulSoup(sr.text[:150_000], "html.parser")
                        sub_tels: list[str] = []
                        for sa in ssoup.find_all("a", href=True):
                            sh = str(sa.get("href") or "")
                            if sh.lower().startswith("tel:"):
                                sub_tels.extend(extract_phones_from_text(sh[4:]))
                            elif sh.lower().startswith("mailto:"):
                                em = sh[7:].split("?")[0].strip()
                                if "@" in em and em not in res.extracted_emails:
                                    res.extracted_emails.append(em)
                        for tag in ssoup(["script", "style", "svg", "noscript"]):
                            tag.decompose()
                        sub_vis = ssoup.get_text(" ", strip=True)
                        res.extracted_phones.extend(sub_tels + extract_phones_from_text(sub_vis))
                except Exception:
                    continue
            res.extracted_phones = list(dict.fromkeys(res.extracted_phones))

        # Sample up to 5 internal links to detect broken links gently
        checked = 0
        for h in hrefs:
            if checked >= 5:
                break
            if not h or h.startswith(("#", "mailto:", "tel:", "javascript:")):
                continue
            full_link = urljoin(res.url, h)
            link_host = (urlparse(full_link).hostname or "").lower()
            if link_host != base_host:
                continue
            checked += 1
            try:
                lr = self.session.head(full_link, timeout=5, allow_redirects=True)
                if lr.status_code >= 400:
                    res.broken_links_count += 1
            except Exception:
                res.broken_links_count += 1

        # Build structured findings
        if not res.https_enabled:
            res.findings.append(
                {
                    "finding_category": "OBSERVED_ISSUE",
                    "observed_finding": "Official website does not enforce HTTPS encryption.",
                    "business_significance": "Mobile browsers display security warnings, reducing diner trust.",
                    "recommended_improvement": "Enable TLS/HTTPS redirection and modernize web hosting.",
                    "evidence_confidence": 0.95,
                }
            )
        else:
            res.findings.append(
                {
                    "finding_category": "OBSERVED_STRENGTH",
                    "observed_finding": f"Official website reachable over HTTPS ({res.response_time_ms} ms).",
                    "business_significance": "Provides an owned digital anchor for local diners.",
                    "recommended_improvement": "Maintain uptime and strengthen conversion journeys.",
                    "evidence_confidence": 0.95,
                }
            )

        if not res.mobile_responsive:
            res.findings.append(
                {
                    "finding_category": "OBSERVED_ISSUE",
                    "observed_finding": "Missing mobile viewport meta tag; site may not scale properly on smartphones.",
                    "business_significance": "Majority of Kolkata restaurant searches occur on mobile devices.",
                    "recommended_improvement": "Responsive mobile redesign for fast menu browsing and tap-to-call.",
                    "evidence_confidence": 0.90,
                }
            )

        if not res.direct_online_ordering:
            res.findings.append(
                {
                    "finding_category": "POTENTIAL_OPPORTUNITY",
                    "observed_finding": "No direct online ordering checkout observed on official website.",
                    "business_significance": "Missed opportunity to convert repeat neighbourhood guests directly without aggregator commissions.",
                    "recommended_improvement": "Implement direct online ordering with UPI payment integration.",
                    "evidence_confidence": 0.85,
                }
            )

        if not res.table_reservation_available:
            res.findings.append(
                {
                    "finding_category": "POTENTIAL_OPPORTUNITY",
                    "observed_finding": "No online table reservation workflow detected on website.",
                    "business_significance": "Guests must call manually during busy evening hours.",
                    "recommended_improvement": "Add automated online & WhatsApp table reservation requests.",
                    "evidence_confidence": 0.85,
                }
            )

        if res.broken_links_count > 0:
            res.findings.append(
                {
                    "finding_category": "OBSERVED_ISSUE",
                    "observed_finding": f"Detected {res.broken_links_count} broken internal link(s) on sampled pages.",
                    "business_significance": "Degrades user journey and search engine crawl quality.",
                    "recommended_improvement": "Repair broken navigation routes and refresh website structure.",
                    "evidence_confidence": 0.90,
                }
            )

        if google_maps_url and not res.whatsapp_integration_visible:
            res.findings.append(
                {
                    "finding_category": "POTENTIAL_OPPORTUNITY",
                    "observed_finding": "No WhatsApp Business click-to-chat integration found on website.",
                    "business_significance": "Instant WhatsApp enquiries for catering, party bookings, and table availability reduce friction.",
                    "recommended_improvement": "Add WhatsApp Business automation and quick-reply menu flow.",
                    "evidence_confidence": 0.80,
                }
            )

        return res
