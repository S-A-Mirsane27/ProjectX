from ._generic_public import scrape

LISTING_URL = "https://www.karlancer.com/search"


async def fetch_projects(limit=250, max_days=21):
    # This adapter uses a generic HTML parser. If the source renders listings with JS
    # or changes markup, the run will report no results/error rather than fabricate data.
    return await scrape(
        "karlancer",
        LISTING_URL,
        "karlancer.com",
        r"/(?:project|projects|job|jobs)/[^/]+",
        limit,
        max_days,
    )
