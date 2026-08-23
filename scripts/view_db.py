import sqlite3
import json

def print_table():
    print("=== SQLite Terminal Viewer ===")
    db_name = input("Enter database path (e.g., backend/agent_admin.db): ").strip()
    table_name = input("Enter table name (e.g., mcp_servers): ").strip()
    columns_input = input("Enter columns to show (comma separated) or leave blank for ALL: ").strip()
    row_id_input = input("Enter row ID to show full JSON for that row (or leave blank for table view): ").strip()

    try:
        conn = sqlite3.connect(db_name)
        # Use Row factory to easily get column names and convert to dict
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        # Determine which columns to select
        query_cols = "*"
        if columns_input:
            cols_list = [c.strip() for c in columns_input.split(',')]
            query_cols = ", ".join(cols_list)
        
        # Mode 1: Single Row JSON View
        if row_id_input:
            cursor.execute(f"SELECT {query_cols} FROM {table_name} WHERE id = ?", (row_id_input,))
            row = cursor.fetchone()
            if not row:
                print(f"\nRow with ID {row_id_input} not found.")
                return
            
            # Convert row to dictionary
            row_dict = dict(row)
            
            # Try to parse stringified JSON columns so they pretty-print properly
            for key, val in row_dict.items():
                if isinstance(val, str) and (val.strip().startswith('{') or val.strip().startswith('[')):
                    try:
                        row_dict[key] = json.loads(val)
                    except ValueError:
                        pass # Not valid JSON, keep as string
                        
            print(f"\n--- Row {row_id_input} ---")
            print(json.dumps(row_dict, indent=2, ensure_ascii=False))
            return

        # Mode 2: Full Table View (No Truncation)
        cursor.execute(f"SELECT {query_cols} FROM {table_name}")
        rows = cursor.fetchall()
        
        if not rows:
            print(f"\nTable '{table_name}' is empty or does not exist.")
            return

        col_names = list(rows[0].keys())
        
        # Convert all values to strings without truncation (replacing newlines to keep table structure)
        formatted_rows = [[str(val).replace('\n', ' ') if val is not None else "NULL" for val in row] for row in rows]
        
        # Calculate dynamic column widths based on the largest item in each column
        col_widths = [max(len(str(item)) for item in col) for col in zip(col_names, *formatted_rows)]
        
        # Create a dynamic format string based on column widths
        format_str = " | ".join([f"{{:<{w}}}" for w in col_widths])
        separator = "-" * (sum(col_widths) + 3 * len(col_widths) - 1)
        
        # Print table header
        print("\n" + separator)
        print(format_str.format(*col_names))
        print(separator)
        
        # Print table rows
        for row in formatted_rows:
            print(format_str.format(*row))
            
        print(separator)

    except sqlite3.Error as e:
        print(f"\n[!] SQLite error: {e}")
    except Exception as e:
        print(f"\n[!] Error: {e}")
    finally:
        if 'conn' in locals():
            conn.close()

if __name__ == "__main__":
    print_table()
