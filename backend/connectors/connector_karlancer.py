from ._generic_public import scrape
LISTING_URL="https://www.karlancer.com/search"
async def fetch_projects(limit=250,max_days=21):
    # Listing and project URL patterns require live verification against site markup before production.
    return await scrape("karlancer",LISTING_URL,"karlancer.com",r"/(?:project|projects|job|jobs)/[^/]+",limit,max_days)
