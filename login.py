import getpass
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://mira.o2switch.net:2083"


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

    return session, result["security_token"]  # e.g. /cpsess1234567890


def get_domains_page_url(session: requests.Session, token: str) -> str:
    """Find the 'Domaines Configurés' link on the dashboard."""
    dash_url = f"{BASE_URL}{token}/frontend/o2switch/index.html"
    resp = session.get(dash_url, timeout=30)
    soup = BeautifulSoup(resp.text, "html.parser")

    link = soup.find("a", id="item_domains")
    if link and link.get("href"):
        return urljoin(dash_url, link["href"])  # .../frontend/o2switch/addon/index.html

    # Fallback if the dashboard markup differs
    return f"{BASE_URL}{token}/frontend/o2switch/addon/index.html"

def get_domains(session: requests.Session, url: str) -> list[dict]:
    resp = session.get(url, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    table = soup.find("table", id="subdomaintbl")
    if table is None:
        raise RuntimeError("Domains table not found (are you on the right page?)")

    domains = []
    # No reliance on <tbody>: it may not exist in the raw HTML
    for row in table.find_all("tr"):
        cells = row.find_all("td")  # header row has <th>, so it's skipped here
        if len(cells) < 3:
            continue

        domain = cells[0].get_text(strip=True)

        docroot_link = cells[1].find("a", id=lambda x: x and x.endswith("_lnk"))
        docroot = docroot_link.get_text(strip=True) if docroot_link else ""

        redirect = cells[2].get_text(strip=True)

        domains.append({"domain": domain, "docroot": docroot, "redirect": redirect})

    return domains

def main():
    username = input("Username: ")
    password = getpass.getpass("Password: ")

    session, token = login(username, password)
    print("Login successful.\n")

    url = get_domains_page_url(session, token)
    domains = get_domains(session, url)

    print(f"{'DOMAIN':<25} {'DOCUMENT ROOT':<40} REDIRECT")
    print("-" * 80)
    for d in domains:
        print(f"{d['domain']:<25} {d['docroot']:<40} {d['redirect']}")

    print(f"\nTotal: {len(domains)} domain(s)")


if __name__ == "__main__":
    main()