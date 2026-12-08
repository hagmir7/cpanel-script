import getpass
import sys
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://mira.o2switch.net:2083"
CONNECT_TIMEOUT = 15
READ_TIMEOUT = 300  # creating a domain can be slow on shared hosting


def login(username: str, password: str) -> tuple[requests.Session, str]:
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})

    resp = session.get(BASE_URL + "/", timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    form = soup.find("form", id="login_form")
    if form is None:
        raise RuntimeError("Login form not found")

    login_url = urljoin(BASE_URL + "/", form.get("action", "/login/"))
    payload = {
        i["name"]: i.get("value", "")
        for i in form.find_all("input")
        if i.get("type") == "hidden" and i.get("name")
    }
    payload["user"] = username
    payload["pass"] = password

    resp = session.post(login_url, params={"login_only": 1}, data=payload, timeout=30)
    try:
        result = resp.json()
    except ValueError:
        raise RuntimeError(f"Unexpected response (HTTP {resp.status_code})")

    if resp.status_code != 200 or "security_token" not in result:
        raise RuntimeError(f"Login failed: {result.get('message', 'invalid login')}")

    return session, result["security_token"]


def list_domains(session: requests.Session, token: str) -> list[str]:
    url = f"{BASE_URL}{token}/frontend/o2switch/addon/index.html"
    resp = session.get(url, params={"itemsperpage": 500}, timeout=30)
    soup = BeautifulSoup(resp.text, "html.parser")
    table = soup.find("table", id="subdomaintbl")
    if table is None:
        return []
    names = []
    for row in table.find_all("tr"):
        cells = row.find_all("td")
        if cells:
            names.append(cells[0].get_text(strip=True))
    return names


def wait_until_listed(session, token, domain, checks=8, delay=15) -> bool:
    """Poll the domain list (never resubmits the form)."""
    for attempt in range(1, checks + 1):
        if domain in list_domains(session, token):
            return True
        print(f"  not listed yet (check {attempt}/{checks}), waiting {delay}s...")
        time.sleep(delay)
    return False


def add_domain_via_form(session, token, domain, docroot, subdomain,
                        ftp_user=None, ftp_pass=None) -> bool:
    page_url = f"{BASE_URL}{token}/frontend/o2switch/addon/index.html"
    resp = session.get(page_url, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    form = soup.find("form", id="mainform")
    if form is None:
        raise RuntimeError("Add-domain form not found")

    action_url = urljoin(page_url, form.get("action", "doadddomain.html"))

    # Hidden fields first (e.g. root_domain), then ours
    payload = {
        i["name"]: i.get("value", "")
        for i in form.find_all("input")
        if i.get("type") == "hidden" and i.get("name")
    }
    payload.update({
        "domain": domain,
        "subdomain": subdomain,
        "dir": docroot.lstrip("/"),
        "go": "Ajouter un domaine",
    })
    if ftp_user and ftp_pass:
        payload.update({
            "create_ftp_account": "on",
            "ftpuser": ftp_user,
            "pass": ftp_pass,
            "pass2": ftp_pass,
        })

    print("Submitting form (this can take a while)...")
    try:
        resp = session.post(
            action_url,
            data=payload,
            headers={"Referer": page_url},
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
        )
        soup = BeautifulSoup(resp.text, "html.parser")
        msgs = soup.select(
            ".alert-success, .alert-danger, .alert-warning, "
            ".error_notice, .cjt_validation_error"
        )
        print(f"HTTP {resp.status_code}")
        for m in msgs:
            text = m.get_text(" ", strip=True)
            if text:
                print("  ->", text)
    except requests.exceptions.ReadTimeout:
        print("Server did not answer in time. It may still be working.")
        print("Checking the domain list instead of resending the request...")

    return wait_until_listed(session, token, domain)


def add_domain_via_api(session, token, domain, docroot, subdomain) -> bool:
    """Alternative: cPanel API2 returns JSON with an explicit 'reason'."""
    print("Calling API2 addaddondomain...")
    try:
        resp = session.get(
            f"{BASE_URL}{token}/json-api/cpanel",
            params={
                "cpanel_jsonapi_apiversion": 2,
                "cpanel_jsonapi_module": "AddonDomain",
                "cpanel_jsonapi_func": "addaddondomain",
                "newdomain": domain,
                "dir": docroot.lstrip("/"),
                "subdomain": subdomain,
            },
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
        )
        data = resp.json()
        print(data)
        result = data.get("cpanelresult", {}).get("data", [{}])[0]
        if result.get("result") == 0:
            print("Refused:", result.get("reason"))
    except requests.exceptions.ReadTimeout:
        print("API call timed out. Checking the domain list...")
    except ValueError:
        print("Response was not JSON.")

    return wait_until_listed(session, token, domain)


def main():
    username = input("Username: ").strip()
    password = getpass.getpass("Password: ")

    domain = input("New domain (e.g. example.com): ").strip().lower()
    if not domain:
        sys.exit("No domain given.")

    docroot = input(f"Document root [public_html/{domain}]: ").strip() or f"public_html/{domain}"
    default_sub = domain.replace(".", "")
    subdomain = input(f"System subdomain [{default_sub}]: ").strip() or default_sub

    ftp_user = ftp_pass = None
    if input("Create an FTP account? (y/N): ").strip().lower() == "y":
        ftp_user = input("FTP username (without @domain): ").strip()
        ftp_pass = getpass.getpass("FTP password: ")

    method = input("Method: [1] form  [2] API (default 1): ").strip() or "1"

    session, token = login(username, password)
    print("Login successful.\n")

    # Don't create it twice
    existing = list_domains(session, token)
    if domain in existing:
        print(f"{domain} is already configured. Nothing to do.")
        return

    if method == "2":
        ok = add_domain_via_api(session, token, domain, docroot, subdomain)
    else:
        ok = add_domain_via_form(session, token, domain, docroot, subdomain,
                                 ftp_user, ftp_pass)

    print()
    if ok:
        print(f"Domain {domain} was added.")
    else:
        print(f"Domain {domain} still does NOT appear in the list.")
        print("Check the messages above, and your DNS (ns1/ns2.o2switch.net).")

    print("\nCurrent addon domains:")
    for name in list_domains(session, token):
        print(" -", name)


if __name__ == "__main__":
    main()