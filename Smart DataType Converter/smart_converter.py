#!/usr/bin/env python3
"""
Data Type Converter - because real-world data is messy as hell

This thing started as a quick script to handle some awful CSV exports from our 
legacy system, then grew tentacles. Now it chews through whatever garbage data 
you throw at it and spits out something actually usable.

Work in progress - there are probably still edge cases that will make it cry.
"""

import re
import json
import math
from decimal import Decimal, InvalidOperation
from datetime import datetime

# Third-party stuff - because reinventing wheels is for suckers
try:
    from dateutil import parser as dateparser
    HAS_DATEPARSER = True
except ImportError:
    # Fallback for when someone forgets to install the good stuff
    HAS_DATEPARSER = False
    print("WARNING: dateutil not found, date parsing will be basic")

import pandas as pd
import click

# Found ujson is faster for big files, but it's optional
try:
    import ujson
    json_dumps = ujson.dumps
    json_loads = ujson.loads
except ImportError:
    # Fine, we'll use the slow built-in stuff
    json_dumps = json.dumps
    json_loads = json.loads
    print("NOTE: ujson not available, using standard json (might be slower)")

# -------------------------------------------------------------------
# Configuration stuff I keep tweaking based on the data nightmares I see
# -------------------------------------------------------------------

# Things that should be treated as NULL - this list keeps growing...
NULL_TOKENS = {"", "na", "n/a", "null", "none", "nan", "-", "--", "nil", "missing", "unknown"}

# Regex to clean numeric strings - because people put commas, currency symbols, 
# and other nonsense in numbers
NUMERIC_GARBAGE_CLEANER = re.compile(r"[^\d\.\-\+eE]")

# What we consider "true" and "false" - added more after that one client 
# used "Y"/"N" and another used "ON"/"OFF"
TRUTHY_VALUES = {"true", "t", "yes", "y", "1", "on", "enabled"}
FALSEY_VALUES = {"false", "f", "no", "n", "0", "off", "disabled"}

# -------------------------------------------------------------------
# Helper functions that exist because real data is awful
# -------------------------------------------------------------------

def looks_like_nothing(value, null_tokens=NULL_TOKENS):
    """
    Check if this value is basically nothing. 
    Returns True for None, empty strings, and all the creative ways 
    people represent missing data.
    """
    if value is None:
        return True
        
    # Handle pandas NA and numpy NaN if they sneak in
    if hasattr(value, '__class__') and 'NaN' in value.__class__.__name__:
        return True
        
    if isinstance(value, float) and math.isnan(value):
        return True
        
    # For everything else, try string comparison
    try:
        cleaned = str(value).strip().lower()
        return cleaned in null_tokens or cleaned == ''
    except:
        # If we can't even convert to string, it's probably problematic
        return False


def try_make_bool(value):
    """
    Attempt to convert to boolean. Returns None if it doesn't look like a boolean.
    I've seen so many weird boolean representations...
    """
    if looks_like_nothing(value):
        return None
        
    text_val = str(value).strip().lower()
    
    if text_val in TRUTHY_VALUES:
        return True
    elif text_val in FALSEY_VALUES:
        return False
        
    return None  # Can't tell what this is supposed to be


def extract_number_from_messy_string(messy_str):
    """
    Try to pull a number out of a string that might have all sorts of garbage.
    Handles percentages, currency symbols, random text, etc.
    """
    if looks_like_nothing(messy_str):
        return None
        
    original = str(messy_str).strip()
    if not original:
        return None
    
    # Special case: percentages (because business people love percentages)
    is_percent = original.endswith('%')
    if is_percent:
        # Strip the % and try to parse what's left
        number_part = original[:-1].strip()
        # Remove any non-numeric characters except decimal, minus, plus
        cleaned = NUMERIC_GARBAGE_CLEANER.sub('', number_part)
        try:
            # Convert percentage to decimal (divide by 100)
            return float(Decimal(cleaned)) / 100.0
        except:
            # If percentage conversion fails, fall through to normal number parsing
            pass
    
    # Normal number cleaning
    cleaned = NUMERIC_GARBAGE_CLEANER.sub('', original)
    
    # If we've removed everything, it wasn't a number
    if not cleaned or cleaned in ('+', '-'):
        return None
    
    # Try different numeric types in order of preference
    try:
        # First try integer if no decimal point and no scientific notation
        if '.' not in cleaned and 'e' not in cleaned.lower():
            return int(cleaned)
    except (ValueError, TypeError):
        pass
    
    # Try Decimal for better precision with decimals
    try:
        decimal_val = Decimal(cleaned)
        # If it's a whole number, return as int for cleaner output
        if decimal_val == decimal_val.to_integral():
            return int(decimal_val)
        return float(decimal_val)  # Float is more compatible with pandas
    except (InvalidOperation, ValueError):
        pass
    
    # Last resort: try float (least precise but most forgiving)
    try:
        return float(cleaned)
    except (ValueError, TypeError):
        return None


def parse_possible_date(date_str):
    """
    Try to parse a date from string. Returns None if it doesn't look date-like.
    Uses dateutil if available for fuzzy parsing, falls back to basic attempts.
    """
    if looks_like_nothing(date_str):
        return None
        
    text_val = str(date_str).strip()
    if not text_val:
        return None
    
    # Quick sanity check - does it look at all like a date?
    # This prevents trying to parse random numbers as dates
    has_date_indicators = any(char in text_val for char in ['/', '-', ':']) or any(
        word in text_val.lower() for word in ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 
                                             'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])
    
    if not has_date_indicators:
        return None
    
    # Try dateutil first if available (much better at fuzzy parsing)
    if HAS_DATEPARSER:
        try:
            return dateparser.parse(text_val, fuzzy=True)
        except:
            pass
    
    # Fallback: try some common formats
    common_formats = [
        '%Y-%m-%d',
        '%m/%d/%Y', 
        '%d/%m/%Y',
        '%Y-%m-%d %H:%M:%S',
        '%m/%d/%Y %H:%M:%S'
    ]
    
    for fmt in common_formats:
        try:
            return datetime.strptime(text_val, fmt)
        except:
            continue
            
    return None


def could_be_json(value):
    """
    Check if this string might be JSON and try to parse it.
    Returns the parsed object if successful, None otherwise.
    """
    if looks_like_nothing(value):
        return None
        
    text_val = str(value).strip()
    if not text_val:
        return None
    
    # Quick check for JSON-like structure
    if not (text_val.startswith(('{', '[')) and text_val.endswith(('}', ']'))):
        return None
    
    try:
        return json_loads(text_val)
    except:
        # Try with standard json as fallback
        try:
            return json.loads(text_val)
        except:
            return None


def looks_like_list(value):
    """
    Check if this value might represent a list/array.
    Could be actual JSON array or pipe/semicolon/comma separated.
    """
    if looks_like_nothing(value):
        return None
        
    # First check if it's proper JSON
    parsed_json = could_be_json(value)
    if isinstance(parsed_json, list):
        return parsed_json
    
    text_val = str(value).strip()
    
    # Check for common list separators
    separators = [';', '|', ',']  # in order of preference
    
    for sep in separators:
        if sep in text_val:
            parts = [part.strip() for part in text_val.split(sep) if part.strip()]
            if len(parts) > 1:  # Only consider it a list if we get multiple items
                return parts
                
    return None


# -------------------------------------------------------------------
# The type inference magic (or desperate guessing, depending on the data)
# -------------------------------------------------------------------

def guess_value_type(value):
    """
    Look at a value and try to guess what type it should be.
    This is the core of the whole system - and the part that needs the most tweaking.
    """
    if looks_like_nothing(value):
        return 'null'
    
    # If it's already a typed value, trust that
    if isinstance(value, bool):
        return 'bool'
    if isinstance(value, int):
        return 'int' 
    if isinstance(value, float):
        return 'float'
    if isinstance(value, Decimal):
        return 'decimal'
    if isinstance(value, (list, tuple)):
        return 'array'
    if isinstance(value, dict):
        return 'object'
    
    # For strings, we need to do actual detective work
    string_val = str(value).strip()
    
    # Check for complex types first
    json_result = could_be_json(string_val)
    if json_result is not None:
        if isinstance(json_result, dict):
            return 'object'
        elif isinstance(json_result, list):
            return 'array'
    
    # Check for date
    if parse_possible_date(string_val) is not None:
        return 'date'
    
    # Check for boolean
    if try_make_bool(string_val) is not None:
        return 'bool'
    
    # Check for number
    numeric_result = extract_number_from_messy_string(string_val)
    if numeric_result is not None:
        if isinstance(numeric_result, int):
            return 'int'
        else:
            return 'float'  # Treat both float and Decimal as 'float' for now
    
    # Check for array-like strings
    if looks_like_list(string_val) is not None:
        return 'array'
    
    # Default fallback - it's probably just a string
    return 'string'


def find_common_type(type1, type2):
    """
    Given two inferred types, figure out what they have in common.
    This is where we make tough decisions about type compatibility.
    """
    if type1 == type2:
        return type1
        
    # Null can be promoted to anything
    if type1 == 'null':
        return type2
    if type2 == 'null':
        return type1
    
    # Type compatibility matrix - this gets tweaked based on real data issues
    compatibility = {
        'bool': {
            'int': 'string',    # bool vs int is ambiguous - treat as string to be safe
            'float': 'string',
            'decimal': 'string', 
            'string': 'string',
            'date': 'string',
            'array': 'string',
            'object': 'string'
        },
        'int': {
            'float': 'float',   # int + float = float
            'decimal': 'decimal',
            'string': 'string',
            'date': 'string',   # This is controversial but dates that look like ints are trouble
            'array': 'string',
            'object': 'string'
        },
        'float': {
            'decimal': 'float', # Prefer float over decimal for compatibility
            'string': 'string',
            'date': 'string',
            'array': 'string', 
            'object': 'string'
        },
        'decimal': {
            'string': 'string',
            'date': 'string',
            'array': 'string',
            'object': 'string'
        },
        'date': {
            'string': 'string', # Date mixed with string becomes string
            'array': 'string',
            'object': 'string'
        },
        'array': {
            'object': 'string', # Array mixed with object is messy
            'string': 'string'
        },
        'object': {
            'string': 'string'
        }
    }
    
    # Look up in compatibility matrix
    if type1 in compatibility and type2 in compatibility[type1]:
        return compatibility[type1][type2]
    elif type2 in compatibility and type1 in compatibility[type2]:
        return compatibility[type2][type1]
    
    # Default fallback - when in doubt, treat as string
    return 'string'


def infer_column_data_type(column_values):
    """
    Look at all values in a column and decide what type the column should be.
    We start with 'null' and progressively find the most specific common type.
    """
    current_type = 'null'
    
    for value in column_values:
        if current_type == 'string':
            # Once we're string, we can't go back to a more specific type
            break
            
        value_type = guess_value_type(value)
        current_type = find_common_type(current_type, value_type)
    
    return current_type


# -------------------------------------------------------------------
# Data coercion - actually converting values to the inferred types
# -------------------------------------------------------------------

def convert_value_to_type(raw_value, target_type):
    """
    Convert a raw value to the specified target type.
    Returns None if conversion fails or value is null-like.
    """
    if looks_like_nothing(raw_value):
        return None
    
    # Handle each target type specifically
    if target_type == 'bool':
        if isinstance(raw_value, bool):
            return raw_value
        return try_make_bool(raw_value)
    
    elif target_type in ('int', 'float', 'decimal'):
        # For numeric types, first try to extract the number
        number = extract_number_from_messy_string(raw_value)
        if number is None:
            return None
            
        if target_type == 'int':
            # Only return if it's actually an integer
            if isinstance(number, int):
                return number
            # Check if float is actually an integer
            elif isinstance(number, float) and number.is_integer():
                return int(number)
            else:
                return None  # Can't convert to int without loss
                
        elif target_type == 'decimal':
            try:
                return Decimal(str(number))
            except:
                return None
                
        else:  # float
            return float(number)
    
    elif target_type == 'date':
        if isinstance(raw_value, datetime):
            return raw_value.isoformat()
            
        date_obj = parse_possible_date(raw_value)
        if date_obj:
            return date_obj.isoformat()
        else:
            return None
    
    elif target_type == 'array':
        # Try various ways this might be an array
        if isinstance(raw_value, (list, tuple)):
            return list(raw_value)
            
        json_array = could_be_json(raw_value)
        if isinstance(json_array, list):
            return json_array
            
        separated_array = looks_like_list(raw_value)
        if separated_array is not None:
            return separated_array
            
        # Fallback: treat as single-element array
        return [str(raw_value)]
    
    elif target_type == 'object':
        json_obj = could_be_json(raw_value)
        if isinstance(json_obj, dict):
            return json_obj
            
        # Fallback: create a simple object with the raw value
        return {'value': str(raw_value)}
    
    else:  # string or anything else
        return str(raw_value)


# -------------------------------------------------------------------
# File I/O and main conversion logic
# -------------------------------------------------------------------

def load_data_file(file_path, sample_size=1000):
    """
    Read the input file and return sample records + column names.
    Handles CSV, TSV, and JSON formats.
    """
    file_ext = file_path.lower()
    
    if file_ext.endswith(('.csv', '.tsv')):
        # CSV/TSV handling
        separator = '\t' if file_ext.endswith('.tsv') else ','
        
        # Read with pandas for consistency, but treat all as strings initially
        df = pd.read_csv(
            file_path, 
            sep=separator, 
            dtype=str, 
            keep_default_na=False,  # Don't auto-convert to NaN
            na_values=[],           # Don't treat any values as NA initially
            low_memory=False,       # Avoid mixed type warnings
            encoding='utf-8'        # Try UTF-8 first
        )
        
        records = df.to_dict('records')
        return records[:sample_size], list(df.columns)
        
    else:
        # Assume JSON or NDJSON
        records = []
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read().strip()
                
            if content.startswith('['):
                # Array JSON
                data = json_loads(content)
                if isinstance(data, list):
                    records = data
            else:
                # NDJSON (newline-delimited JSON)
                for line_num, line in enumerate(content.splitlines()):
                    line = line.strip()
                    if line:
                        try:
                            records.append(json_loads(line))
                        except:
                            # Try with standard json as fallback
                            try:
                                records.append(json.loads(line))
                            except:
                                print(f"Warning: Could not parse line {line_num + 1} as JSON")
                                continue
                                
        except Exception as e:
            print(f"Error reading JSON file: {e}")
            return [], []
        
        # Extract all unique column names from records
        all_columns = set()
        for record in records:
            if isinstance(record, dict):
                all_columns.update(record.keys())
                
        return records[:sample_size], sorted(all_columns)


def analyze_data_schema(records, columns, max_sample=1000):
    """
    Analyze the sample records to infer data types for each column.
    """
    schema = {}
    
    for column in columns:
        # Get sample values for this column
        sample_values = [rec.get(column) for rec in records[:max_sample]]
        inferred_type = infer_column_data_type(sample_values)
        schema[column] = inferred_type
        
    return schema


def process_and_convert_data(input_file, output_base, output_formats, sample_size=500, 
                           custom_null_tokens=None, forced_types=None):
    """
    Main conversion function - reads, analyzes, converts, and writes data.
    """
    # Update null tokens if custom ones provided
    if custom_null_tokens:
        global NULL_TOKENS
        NULL_TOKENS.update([token.lower().strip() for token in custom_null_tokens])
    
    print(f"Reading {input_file}...")
    sample_records, all_columns = load_data_file(input_file, sample_size)
    
    if not sample_records:
        print("No data found or could not read file")
        return None
    
    print(f"Found {len(sample_records)} sample records with {len(all_columns)} columns")
    print("Analyzing data types...")
    
    # Infer schema from sample
    schema = analyze_data_schema(sample_records, all_columns, sample_size)
    
    # Apply any forced types
    if forced_types:
        schema.update(forced_types)
        print(f"Applied {len(forced_types)} forced type overrides")
    
    # Read full dataset and convert
    print("Processing full dataset...")
    full_records, _ = load_data_file(input_file, sample_size=9999999)  # Read all
    
    converted_data = []
    for record in full_records:
        converted_record = {}
        for column in all_columns:
            target_type = schema.get(column, 'string')
            converted_value = convert_value_to_type(record.get(column), target_type)
            converted_record[column] = converted_value
        converted_data.append(converted_record)
    
    # Create DataFrame for easier output handling
    df = pd.DataFrame(converted_data, columns=all_columns)
    
    # Generate output files
    results = {
        'schema': schema,
        'total_rows': len(df),
        'output_files': []
    }
    
    # CSV output
    if 'csv' in output_formats:
        csv_file = f"{output_base}.cleaned.csv"
        # For CSV, we need to handle complex types by converting to JSON strings
        csv_df = df.copy()
        for column, data_type in schema.items():
            if data_type in ['object', 'array']:
                csv_df[column] = csv_df[column].apply(
                    lambda x: json_dumps(x, ensure_ascii=False) if x is not None else ""
                )
        csv_df.to_csv(csv_file, index=False, encoding='utf-8')
        results['output_files'].append(('csv', csv_file))
        print(f"CSV output: {csv_file}")
    
    # JSON output  
    if 'json' in output_formats:
        json_file = f"{output_base}.cleaned.json"
        with open(json_file, 'w', encoding='utf-8') as f:
            json_dumps(df.to_dict('records'), f, ensure_ascii=False, indent=2)
        results['output_files'].append(('json', json_file))
        print(f"JSON output: {json_file}")
    
    # Parquet output
    if 'parquet' in output_formats:
        parquet_file = f"{output_base}.cleaned.parquet"
        pq_df = df.copy()
        # Convert date strings to proper datetime for parquet
        for column, data_type in schema.items():
            if data_type == 'date':
                pq_df[column] = pd.to_datetime(pq_df[column], errors='coerce')
        pq_df.to_parquet(parquet_file, index=False)
        results['output_files'].append(('parquet', parquet_file))
        print(f"Parquet output: {parquet_file}")
    
    # Write schema report
    schema_file = f"{output_base}.schema.json"
    with open(schema_file, 'w', encoding='utf-8') as f:
        json_dumps(results, f, ensure_ascii=False, indent=2)
    
    print(f"Schema report: {schema_file}")
    print(f"Conversion complete! Processed {len(df)} rows.")
    
    return results


# -------------------------------------------------------------------
# CLI interface
# -------------------------------------------------------------------

@click.group()
def cli():
    """Data Type Converter - Because your data is messier than you think."""
    pass


@cli.command()
@click.argument('input_file', type=click.Path(exists=True))
@click.option('--output', '-o', default='converted_data', 
              help='Base name for output files (without extension)')
@click.option('--format', '-f', multiple=True, 
              type=click.Choice(['csv', 'json', 'parquet']), 
              default=['csv'],
              help='Output formats (can specify multiple)')
@click.option('--sample-size', '-s', default=1000,
              help='Number of rows to sample for type inference')
@click.option('--null-token', multiple=True,
              help='Additional tokens to treat as NULL values')
@click.option('--force-type', multiple=True,
              help='Force specific column types (format: column:type)')
@click.option('--verbose', '-v', is_flag=True, help='Verbose output')
def convert(input_file, output, format, sample_size, null_token, force_type, verbose):
    """
    Convert messy data files to clean, typed data.
    
    This tool attempts to automatically detect data types in your CSV or JSON files
    and convert them to properly typed output files. It handles common data issues
    like mixed types, null representations, and string formatting.
    """
    if verbose:
        print(f"Starting conversion of {input_file}")
        print(f"Output base: {output}")
        print(f"Formats: {', '.join(format)}")
        print(f"Sample size: {sample_size}")
    
    # Parse forced types
    type_overrides = {}
    for type_spec in force_type:
        if ':' in type_spec:
            col_name, col_type = type_spec.split(':', 1)
            type_overrides[col_name.strip()] = col_type.strip().lower()
        else:
            print(f"Warning: Ignoring invalid type specification: {type_spec}")
    
    if verbose and type_overrides:
        print(f"Type overrides: {type_overrides}")
    
    try:
        results = process_and_convert_data(
            input_file=input_file,
            output_base=output,
            output_formats=format,
            sample_size=sample_size,
            custom_null_tokens=list(null_token),
            forced_types=type_overrides
        )
        
        if results:
            print("\n=== Conversion Summary ===")
            print(f"Total rows processed: {results['total_rows']}")
            print("Output files:")
            for file_type, file_path in results['output_files']:
                print(f"  - {file_type}: {file_path}")
            print(f"Schema: {output}.schema.json")
        else:
            print("Conversion failed - no results returned")
            return 1
            
    except Exception as e:
        print(f"Error during conversion: {e}")
        if verbose:
            import traceback
            traceback.print_exc()
        return 1
    
    return 0


if __name__ == '__main__':
    cli()