import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from bs4 import BeautifulSoup
import pymongo
import time
import random
import os
import certifi
import ssl
from datetime import datetime
from urllib.parse import urlparse
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Fix SSL issues
os.environ['SSL_CERT_FILE'] = certifi.where()
ssl._create_default_https_context = ssl._create_unverified_context

# --- Configuration (Based on example.spec.ts and local environment) ---
DB_NAME = 'appAgg'
CATEGORY = 'fitness'
SOURCE_COLLECTION = f'{CATEGORY}_urls'
TARGET_COLLECTION = f'{CATEGORY}_apps'

# MongoDB Configuration from Environment
MONGO_USER = os.getenv("MONGO_USER", "root")
MONGO_PASS = os.getenv("MONGO_PASS", "root")
MONGO_HOST = os.getenv("MONGO_HOST", "127.0.0.1")
MONGO_PORT = os.getenv("MONGO_PORT", "27018")
MONGO_OPTIONS = os.getenv("MONGO_OPTIONS", "") # e.g. "parse-apps?loadBalanced=true..."

CONNECTION_STRING = f"mongodb://{MONGO_USER}:{MONGO_PASS}@{MONGO_HOST}:{MONGO_PORT}/"
if MONGO_OPTIONS:
    if not MONGO_OPTIONS.startswith('/'):
        CONNECTION_STRING += MONGO_OPTIONS
    else:
        CONNECTION_STRING = f"mongodb://{MONGO_USER}:{MONGO_PASS}@{MONGO_HOST}:{MONGO_PORT}{MONGO_OPTIONS}"
USER_DATA_DIR = r"c:\Users\idlew\Documents\scrapper_chrome_profile"
print("CONNECTION_STRING", CONNECTION_STRING)
def create_driver():
    """Initializes undetected_chromedriver with persistent profile support."""
    options = uc.ChromeOptions()
    options.add_argument("--disable-popup-blocking")
    if USER_DATA_DIR:
        options.add_argument(f"--user-data-dir={USER_DATA_DIR}")
    
    # Stability flags
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    
    driver = uc.Chrome(options=options)
    driver.set_page_load_timeout(30)
    return driver

def parse_website_link(soup):
    """
    Python implementation of the TS evaluate() logic for finding 'Website:' link.
    """
    bold_elements = soup.find_all('b')
    website_bold = next((b for b in bold_elements if b.get_text(strip=True) == 'Website:'), None)
    
    if website_bold:
        # Try finding as sibling
        curr = website_bold.next_sibling
        while curr:
            if curr.name == 'a':
                return {
                    'href': curr.get('href'),
                    'title': curr.get('title') or curr.get_text(strip=True)
                }
            if curr.name and curr.name != 'a':
                break
            curr = curr.next_sibling
            
        # Try finding in parent's children if not found as direct sibling string
        parent = website_bold.parent
        if parent:
            link = parent.find('a')
            if link:
                return {
                    'href': link.get('href'),
                    'title': link.get('title') or link.get_text(strip=True)
                }
    return None

def main():
    client = None
    driver = None
    
    try:
        # 1. MongoDB Connection
        print(f"🔗 Connecting to MongoDB: {CONNECTION_STRING}")
        client = pymongo.MongoClient(CONNECTION_STRING)
        db = client[DB_NAME]
        source_col = db[SOURCE_COLLECTION]
        target_col = db[TARGET_COLLECTION]

        # Initialize driver once for the whole run
        driver = create_driver()
        print("🌐 Browser launched.")

        while True:
            consecutive_failures = 0
            # 2. Batch Claiming (Parallel safe: gets 100 URLs and marks as in_progress)
            print("\n🔍 Finding batch of 100 unparsed URLs...")
            
            # Get candidates that are not finished and not currently being processed
            cursor = source_col.find({ "parsed": 
                { "$nin": [True, "in_progress"] } 
            }).limit(100) 


            urls_to_process = []
            for doc in cursor:
                if len(urls_to_process) >= 100:
                    break
                
                url = doc['url']
                
                # Safety check: skip if already in target collection
                #if target_col.find_one({'pageLink': url}):
                #    source_col.update_one({'_id': doc['_id']}, {'$set': {'parsed': True}})
                #     continue
                    
                # Atomic claim for parallel safety
                result = source_col.find_one_and_update(
                    {'_id': doc['_id'], 'parsed': {'$nin': [True, 'in_progress']}},
                    {'$set': {'parsed': 'in_progress'}}
                )
                # print("Result ", result)
                if result:
                    urls_to_process.append(url)

            if not urls_to_process:
                print("✅ No more unparsed URLs found. Task completed!")
                break

            print(f"🚀 Claimed {len(urls_to_process)} URLs for this batch.")

            # 4. Processing Loop
            for i, url in enumerate(urls_to_process):
                print(f"\n📄 Batch Item [{i+1}/{len(urls_to_process)}] Processing: {url}")
                
                try:
                    driver.get(url)
                    # Wait for internal network idle state (approximated with sleep)
                    time.sleep(2.0 + random.random() * 2)

                    # Handle Consent Banner
                    try:
                        ok_buttons = driver.find_elements(By.CSS_SELECTOR, 'p.fc-button-label')
                        for btn in ok_buttons:
                            if 'OK' in btn.text:
                                btn.click()
                                time.sleep(0.6)
                                break
                    except:
                        pass

                    soup = BeautifulSoup(driver.page_source, 'html.parser')
                    
                    # Extract Description
                    description = None
                    desc_elem = soup.select_one('#odesc')
                    if desc_elem:
                        description = desc_elem.get_text(strip=True)

                    # Extract Name (H1)
                    h1_title = None
                    h1_elem = soup.find('h1')
                    if h1_elem:
                        h1_title = h1_elem.get_text(strip=True)

                    if not h1_title:
                        print(f"      ⚠️ No name found for {url}. Reverting status.")
                        source_col.update_one({'url': url}, {'$set': {'parsed': False}})
                        consecutive_failures += 1
                        if consecutive_failures >= 10:
                            print("❌ 3 consecutive failures. Stopping execution.")
                            return
                        continue
                            
                    # Extract Website Link
                    website_data = parse_website_link(soup)
                    website_href = website_data['href'] if website_data else None
                    website_title = website_data['title'] if website_data else None

                    opened_page_url = None

                    # Handle Popup (#gbt2)
                    try:
                        gbt_elements = driver.find_elements(By.ID, 'gbt2')
                        if gbt_elements:
                            print("      📝 Found AppStore link. Opening...")
                            main_handle = driver.current_window_handle
                            gbt_elements[0].click()
                            time.sleep(2.5) # Wait for popup window
                            
                            handles = driver.window_handles
                            if len(handles) > 1:
                                # Switch to the new tab/window
                                new_handle = [h for h in handles if h != main_handle][0]
                                driver.switch_to.window(new_handle)
                                
                                opened_page_url = driver.current_url
                                
                                # If website_href is missing, try to get it from privacy policy link
                                if not website_href:
                                    try:
                                        # Target link: #privacyHeader .header-container a
                                        privacy_link = driver.find_element(By.CSS_SELECTOR, '#privacyHeader .header-container a')
                                        href = privacy_link.get_attribute('href')
                                        if href:
                                            parsed = urlparse(href)
                                            website_href = f"{parsed.scheme}://{parsed.netloc}"
                                    except:
                                        pass
                                elif website_href:
                                    # Normalize to origin
                                    parsed = urlparse(website_href)
                                    website_href = f"{parsed.scheme}://{parsed.netloc}"

                                driver.close()
                                driver.switch_to.window(main_handle)
                    except Exception as e:
                        print(f"      ⚠️ Popup handling error: {e}")

                    # 5. Save Record
                    document = {
                        'pageLink': url,
                        'websiteHref': website_href,
                        'websiteTitle': website_title,
                        'appStoreURL': opened_page_url,
                        'name': h1_title,
                        'description': description,
                        'scraped_at': datetime.now()
                    }
                    
                    target_col.replace_one({'pageLink': url}, document, upsert=True)
                    
                    # Flag as parsed in source collection
                    source_col.update_one({'url': url}, {'$set': {'parsed': True}})
                    
                    print(f"      💾 Saved and marked as parsed: {h1_title or 'Untitled'}")

                    # Reset failures on success
                    consecutive_failures = 0

                    # Human-like delay
                    delay = random.uniform(2.0, 4.0)
                    time.sleep(delay)

                except Exception as page_error:
                    print(f"   ❌ Error on page {url}: {page_error}")
                    source_col.update_one({'url': url}, {'$set': {'parsed': False}})
                    consecutive_failures += 1
                    if consecutive_failures >= 3:
                        print("❌ 3 consecutive failures. Stopping execution.")
                        return
                    continue

            print(f"\n📦 Finished batch of {len(urls_to_process)}. Checking for more...")
            time.sleep(5) # Brief rest between batches

    except Exception as e:
        print(f"🛑 Critical error: {e}")
    finally:
        if driver:
            driver.quit()
        if client:
            client.close()
        print("\n👋 Process finished.")

if __name__ == "__main__":
    main()
