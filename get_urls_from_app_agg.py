
import undetected_chromedriver as uc
from bs4 import BeautifulSoup
import pymongo
import time
import random
import os
import certifi
import ssl
from datetime import datetime
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Fix SSL issues (copied from existing project scripts)
os.environ['SSL_CERT_FILE'] = certifi.where()
ssl._create_default_https_context = ssl._create_unverified_context

# --- Configuration (Transferred from get-urls.spec.ts) ---
END_PAGE = 250
SELECTED_CAT = 'fitness'
DB_NAME = 'appAgg'

# MongoDB Configuration from Environment
MONGO_USER = os.getenv("MONGO_USER", "root")
MONGO_PASS = os.getenv("MONGO_PASS", "root")
MONGO_HOST = os.getenv("MONGO_HOST", "127.0.0.1")
MONGO_PORT = os.getenv("MONGO_PORT", "27018")
MONGO_OPTIONS = os.getenv("MONGO_OPTIONS", "") 

CONNECTION_STRING = f"mongodb://{MONGO_USER}:{MONGO_PASS}@{MONGO_HOST}:{MONGO_PORT}/"
if MONGO_OPTIONS:
    if not MONGO_OPTIONS.startswith('/'):
        CONNECTION_STRING += MONGO_OPTIONS
    else:
        CONNECTION_STRING = f"mongodb://{MONGO_USER}:{MONGO_PASS}@{MONGO_HOST}:{MONGO_PORT}{MONGO_OPTIONS}"

CATS = {
    'fitness': {'id': 373, 'days': 145},
    'business': {'id': 368, 'days': 250},
    'lifestyle': {'id':374, 'days': 250}
}


# --- Chrome Persistence Settings ---
# Set a path to keep your VPN/Logins active. 
# Example: r"C:\Users\Name\AppData\Local\Google\Chrome\User Data\ScraperProfile"
USER_DATA_DIR = r"c:\Users\idlew\Documents\scrapper_chrome_profile" 
EXTENSION_PATH = None

def create_driver():
    """Matches the driver creation pattern in existing .py scripts with persistence support."""
    options = uc.ChromeOptions()
    options.add_argument("--disable-popup-blocking")
    options.add_argument("--disable-background-timer-throttling")
    options.add_argument("--disable-backgrounding-occluded-windows")
    options.add_argument("--disable-renderer-backgrounding")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")

    if USER_DATA_DIR:
        options.add_argument(f"--user-data-dir={USER_DATA_DIR}")
    if EXTENSION_PATH:
        options.add_argument(f"--load-extension={EXTENSION_PATH}")

    # Uncomment next line for headless mode if preferred
    # options.add_argument("--headless")
    
    driver = uc.Chrome(options=options)
    return driver


def run_scraper(direction, start_page=0):
    db_table = f"{SELECTED_CAT}_urls"
    cat_config = CATS[SELECTED_CAT]
    
    client = None
    driver = None
    
    try:
        # 1. Database Connection
        print(f"🔗 Connecting to MongoDB: {CONNECTION_STRING}")
        client = pymongo.MongoClient(CONNECTION_STRING)
        db = client[DB_NAME]
        collection = db[db_table]
        parse_collection = db['parse']
        print(f"✅ Connected. Targeted collection: {db_table} (Direction: {direction})")

        # Fetch already parsed pages to skip them
        parsed_pages = set(parse_collection.distinct(
            'success_page', 
            {'selected_cat': SELECTED_CAT, 'direction': direction}
        ))
        print(f"ℹ️ Found {len(parsed_pages)} already parsed pages. They will be skipped.")

        # 2. Browser Initialization
        driver = create_driver()
        print(f"🚀 Browser launched successfully for {direction} run.")

        # 3. Main Pagination Loop
        for page_num in range(start_page, END_PAGE + 1):
            if page_num in parsed_pages:
                print(f"⏭️ Skipping already parsed page {page_num}")
                continue

            url = (
                f"https://appagg.com/search/%40lng%20en%20"
                f"%3E%20%40dtdaysagomax%20{cat_config['days']}%20"
                f"%3E%20%40rmin%203:{cat_config['id']}/"
                f"by_id:{direction}/page-{page_num}.html?hl=en"
            )
            
            print(f"\n📄 [{direction}][{page_num}/{END_PAGE}] Processing: {url}")

            try:
                driver.get(url)
                
                # Wait for content to load (matches logic of awaiting links in TS)
                # Playwright's waitFor() is more reactive, so we use a safe sleep here
                time.sleep(3.0 + random.random() * 2) 
                
                soup = BeautifulSoup(driver.page_source, "html.parser")
                
                # Selector Match: '.si_tit a'
                link_elements = soup.select('.si_tit a')
                
                if not link_elements:
                    print(f"   ⚠️ No links found on page {page_num}. Content might not have loaded or selector changed.")
                    # Optional: Take screenshot or save HTML for debugging
                    continue

                documents = []
                for a in link_elements:
                    href = a.get('href', '')
                    name = a.get_text(strip=True)
                    
                    if href:
                        # Normalize URL
                        full_url = href if href.startswith('http') else f"https://appagg.com{href}"
                        
                        documents.append({
                            'url': full_url,
                            'name': name,
                            'direction': direction,
                            'page': page_num,
                            'scrapedAt': datetime.now()
                        })

                # 4. Save to MongoDB after each successful page
                if documents:
                    result = collection.insert_many(documents)
                    print(f"   💾 Saved {len(result.inserted_ids)} hrefs to MongoDB.")
                    
                    # Log successful page to 'parse' collection
                    parse_collection.insert_one({
                        'selected_cat': SELECTED_CAT,
                        'success_page': page_num,
                        'direction': direction,
                        'scraped_at': datetime.now()
                    })
                    print(f"   📝 Logged page {page_num} to 'parse' collection.")
                else:
                    print("   ⏭️ No valid hrefs found to save.")

                # 5. Random Delay (matched to TS logic/intent)
                if page_num < END_PAGE:
                    # TS code said 500-1500ms but comment said 2-5s. 
                    # We use 2-4s for better safety on a real site like AppAgg.
                    delay = random.uniform(2.0, 4.0)
                    print(f"   ⏳ Waiting {delay:.2f}s before next page...")
                    time.sleep(delay)

            except Exception as page_error:
                print(f"   ❌ Error on page {page_num}: {page_error}")
                continue

    except Exception as e:
        print(f"🛑 Critical error in scraper ({direction}): {e}")
    finally:
        if driver:
            driver.quit()
            print(f"\n👋 Browser session for {direction} closed.")
        if client:
            client.close()
            print(f"🔌 MongoDB connection for {direction} closed.")


if __name__ == "__main__":
    # Configure run settings for each direction
    # You can set different START_PAGE for 'asc' or 'desc' here
    RUN_CONFIG = [
        {'direction': 'asc', 'start_page': 0},
        {'direction': 'desc', 'start_page': 0}
    ]

    for config in RUN_CONFIG:
        d = config['direction']
        s = config['start_page']
        
        print(f"\n{'='*20} STARTING {d.upper()} RUN (Start Page: {s}) {'='*20}")
        run_scraper(direction=d, start_page=s)
        
        # If this is not the last run, wait a bit
        if config != RUN_CONFIG[-1]:
            wait_between_runs = 10
            print(f"\n💤 Waiting {wait_between_runs} seconds between runs...")
            time.sleep(wait_between_runs)
            
    print("\n✅ All scraper runs completed!")
