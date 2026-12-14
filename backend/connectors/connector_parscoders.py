from ._generic_public import scrape

LISTING_URL = "https://parscoders.com/project"


async def fetch_projects(limit=250, max_days=21):
    # Uses the generic HTML parser; live markup/API compatibility still requires a real scan.
    return await scrape(
        "parscoders",
        LISTING_URL,
        "parscoders.com",
        r"/project/[^/]+",
        limit,
        max_days,
    )
