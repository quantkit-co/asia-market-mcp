"""Exchange holidays used by market_status. Offline data, copied from the exchanges' own notices (checked 2026-11-27).

A year that is not listed here is unknown: market_status then falls back to weekday hours and says so.
Severe-weather closures and later changes by an exchange are not covered.

HK: HKEX circulars CT/075/25 (2026) and CT/077/26 (2027), securities market holiday schedule.
CN: SSE notice 2025 No. 45, "2026 holiday closures" (weekday closures only; weekends are closed anyway).
US: NYSE "Holidays & Trading Hours", https://www.nyse.com/markets/hours-calendars (2026 and 2027).
"""

HK_HOLIDAYS = {
    2026: {
        "01-01": "The first day of January", "02-17": "Lunar New Year's Day", "02-18": "The second day of Lunar New Year",
        "02-19": "The third day of Lunar New Year", "04-03": "Good Friday", "04-06": "The day following Ching Ming Festival",
        "04-07": "The day following Easter Monday", "05-01": "Labour Day", "05-25": "The day following the Birthday of the Buddha",
        "06-19": "Tuen Ng Festival", "07-01": "HKSAR Establishment Day", "10-01": "National Day",
        "10-19": "The day following Chung Yeung Festival", "12-25": "Christmas Day",
    },
    2027: {
        "01-01": "The first day of January", "02-08": "The third day of Lunar New Year", "02-09": "The fourth day of Lunar New Year",
        "03-26": "Good Friday", "03-29": "Easter Monday", "04-05": "Ching Ming Festival", "05-13": "The Birthday of the Buddha",
        "06-09": "Tuen Ng Festival", "07-01": "HKSAR Establishment Day", "09-16": "The day following the Chinese Mid-Autumn Festival",
        "10-01": "National Day", "10-08": "Chung Yeung Festival", "12-27": "The first weekday after Christmas Day",
    },
}

# Morning session only (eves of Lunar New Year, Christmas and New Year).
HK_HALF_DAYS = {
    2026: {"02-16", "12-24", "12-31"},
    2027: {"02-05", "12-24", "12-31"},
}

CN_HOLIDAYS = {
    2026: {
        "01-01": "New Year", "01-02": "New Year",
        "02-16": "Spring Festival", "02-17": "Spring Festival", "02-18": "Spring Festival", "02-19": "Spring Festival",
        "02-20": "Spring Festival", "02-23": "Spring Festival",
        "04-06": "Qingming Festival",
        "05-01": "Labour Day", "05-04": "Labour Day", "05-05": "Labour Day",
        "06-19": "Dragon Boat Festival",
        "09-25": "Mid-Autumn Festival",
        "10-01": "National Day", "10-02": "National Day", "10-05": "National Day", "10-06": "National Day", "10-07": "National Day",
    },
}

US_HOLIDAYS = {
    2026: {
        "01-01": "New Year's Day", "01-19": "Martin Luther King, Jr. Day", "02-16": "Washington's Birthday", "04-03": "Good Friday",
        "05-25": "Memorial Day", "06-19": "Juneteenth", "07-03": "Independence Day (observed)", "09-07": "Labor Day",
        "11-26": "Thanksgiving Day", "12-25": "Christmas Day",
    },
    2027: {
        "01-01": "New Year's Day", "01-18": "Martin Luther King, Jr. Day", "02-15": "Washington's Birthday", "03-26": "Good Friday",
        "05-31": "Memorial Day", "06-18": "Juneteenth (observed)", "07-05": "Independence Day (observed)", "09-06": "Labor Day",
        "11-25": "Thanksgiving Day", "12-24": "Christmas Day (observed)",
    },
}

# Close at 13:00 New York time (late trading ends at 17:00).
US_EARLY_CLOSES = {
    2026: {"11-27", "12-24"},
    2027: {"11-26"},
}
