import csv
import requests
import json
import sys

# -------------------------------------------------------------------
# --- 1. CONFIGURATION: EDIT THESE 4 VALUES ---
# -------------------------------------------------------------------

# Your OpenProject instance URL (e.g., "http://localhost:8080")
OP_URL = "http://localhost:8080"

# Your API key (a normal key is fine)
API_KEY = "API Key" # Paste your key

# Your Project ID (the name in the URL, e.g., "my-construction-project")
PROJECT_ID = "Project ID" 

# The name of your CSV file
CSV_FILE_NAME = "schedule.csv"

# -------------------------------------------------------------------
# --- 2. SCRIPT: DO NOT EDIT BELOW THIS LINE ---
# -------------------------------------------------------------------

def build_api_map(base_url, endpoint, auth, key_field='name'):
    """Fetches all items from a paged API endpoint and builds a map."""
    print(f"Building map for {endpoint}...")
    item_map = {}
    offset = 1
    page_size = 100
    
    while True:
        try:
            url = f"{base_url}{endpoint}?offset={offset}&pageSize={page_size}"
            response = requests.get(url, auth=auth)
            response.raise_for_status()
            data = response.json()
            
            elements = data.get('_embedded', {}).get('elements', [])
            if not elements:
                break  # No more items
                
            for item in elements:
                key = item.get(key_field)
                href = item.get('_links', {}).get('self', {}).get('href')
                if key and href:
                    item_map[key] = href
                    
            if (offset * page_size) >= data.get('total', 0):
                break # Reached the end
            
            offset += 1
            
        except requests.exceptions.RequestException as e:
            print(f"  > ERROR: Could not fetch {url}. Error: {e}")
            return None

    print(f"  > Done. Found {len(item_map)} items.")
    return item_map

def build_project_schema_map(base_url, project_id, auth, headers):
    """
    Fetches the project's work package form to find ALL field names,
    including custom fields. This is the fix for Community Edition.
    """
    print("Building project schema map (for standard & custom fields)...")
    schema_map = {}
    
    url = f"{base_url}/api/v3/projects/{project_id}/work_packages/form"
    
    try:
        response = requests.post(url, auth=auth, headers=headers)
        response.raise_for_status()
        data = response.json()

        schema = data.get('_embedded', {}).get('schema', {})
        
        for api_id, details in schema.items():
            if isinstance(details, dict):
                field_name = details.get('name')
                if field_name:
                    schema_map[field_name] = api_id
        
        print(f"  > Done. Found {len(schema_map)} total fields.")
        return schema_map
        
    except requests.exceptions.RequestException as e:
        print(f"  > ERROR: Could not fetch project schema at {url}.")
        print(f"  > This might be a permissions issue or wrong Project ID.")
        print(f"  > Error: {e}")
        return None

def process_csv_import(maps, auth, headers):
    """Reads the CSV and creates work packages."""
    print(f"\nStarting import of '{CSV_FILE_NAME}'...")
    
    # -----------------------------------------------------------------
    # --- THIS IS THE FIX: We post directly to the project's endpoint ---
    # -----------------------------------------------------------------
    create_wp_endpoint = f"{OP_URL}/api/v3/projects/{PROJECT_ID}/work_packages"
    # -----------------------------------------------------------------

    # Get all the maps
    status_map = maps.get('statuses')
    type_map = maps.get('types')
    assignee_map = maps.get('users')
    
    schema_map = maps.get('schema')

    try:
        with open(CSV_FILE_NAME, mode='r', encoding='utf-8-sig') as file:
            csv_reader = csv.DictReader(file)
            
            for i, row in enumerate(csv_reader):
                subject = row.get("Subject")
                if not subject:
                    print(f"Skipping row {i+2}: No Subject.")
                    continue

                print(f"--- Processing: {subject} ---")
                
                # --- THIS IS THE FIX: Start with an empty payload ---
                # We no longer need to add the project link manually
                payload = {"_links": {}}
                # ----------------------------------------------------

                for csv_col_name, value in row.items():
                    if not value:
                        continue  # Skip empty cells

                    api_id = schema_map.get(csv_col_name)

                    if not api_id:
                        print(f"  > WARNING: Column '{csv_col_name}' not found in project schema. Skipping column.")
                        continue
                    
                    # 1. Ignore read-only fields
                    if api_id in ['id', 'project', 'lockVersion']:
                        continue 
                    
                    # 2. Check if this field is a "link" (like Status, Type, Assignee)
                    elif api_id in ['status', 'type', 'assignee', 'priority']:
                        link_map = maps.get(api_id + 'es', maps.get(api_id + 's')) 
                        if api_id == 'assignee': link_map = assignee_map 
                        
                        href = link_map.get(value)
                        if href:
                            payload["_links"][api_id] = {"href": href}
                        else:
                            print(f"  > WARNING: Value '{value}' for '{csv_col_name}' not found in map. Skipping field.")
                    
                    # 3. Check if it's the special "description" object
                    elif api_id == 'description':
                        payload[api_id] = {"raw": value}

                    # 4. It's a normal field (Subject, Date, or Custom Field)
                    else:
                        try:
                            payload[api_id] = float(value)
                        except ValueError:
                            payload[api_id] = value
                
                # Check for a 'type' and add a default if missing
                if "type" not in payload["_links"]:
                    if type_map and len(type_map) > 0:
                        default_type_name = list(type_map.keys())[0]
                        default_type_href = list(type_map.values())[0]
                        payload["_links"]["type"] = {"href": default_type_href}
                        print(f"  > WARNING: No 'Type' found in CSV. Assigning default: '{default_type_name}'.")
                    else:
                        print(f"  > FAILED: No 'Type' found in CSV and no default types are available.")
                        continue 

                # --- Send the API request ---
                try:
                    response = requests.post(
                        create_wp_endpoint,
                        auth=auth,
                        headers=headers,
                        data=json.dumps(payload)
                    )
                    
                    if response.status_code == 201: # 201 == Created
                        print(f"  > SUCCESS: Created work package.")
                    else:
                        print(f"  > FAILED: Could not create work package.")
                        print(f"  > Response: {response.status_code} - {response.text}")
                        
                except requests.exceptions.RequestException as e:
                    print(f"  > FAILED: Connection error: {e}")

    except FileNotFoundError:
        print(f"FATAL ERROR: The file '{CSV_FILE_NAME}' was not found.")
    except Exception as e:
        print(f"An unexpected error occurred: {e}")

def main():
    """Main function to run the importer."""
    print("--- Starting OpenProject Smart Importer (Community Edition Fix) ---")
    
    auth = ("apikey", API_KEY)
    headers = {"Content-Type": "application/json"}

    # --- Auto-build all maps ---
    maps = {}
    maps['statuses'] = build_api_map(OP_URL, "/api/v3/statuses", auth)
    maps['types'] = build_api_map(OP_URL, "/api/v3/types", auth)
    maps['users'] = build_api_map(OP_URL, "/api/v3/users", auth, key_field='name')
    maps['priorities'] = build_api_map(OP_URL, "/api/v3/priorities", auth)
    
    maps['schema'] = build_project_schema_map(OP_URL, PROJECT_ID, auth, headers)

    if not all(maps.values()):
        print("\nFATAL ERROR: One or more maps failed to build. Cannot continue.")
        sys.exit(1)
        
    # --- FIX: We no longer need to delete the 'Project' map ---
    # It will be skipped automatically.
    
    process_csv_import(maps, auth, headers)
    
    print("\n--- Import Complete ---")

if __name__ == "__main__":
    main()