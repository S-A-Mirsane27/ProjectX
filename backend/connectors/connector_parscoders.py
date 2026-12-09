from ._generic_public import scrape
LISTING_URL="https://parscoders.com/project"
async def fetch_projects(limit=250,max_days=21):
    # Public project index confirmed; extraction is kept separate and reports failures instead of fabricating data.
    return await scrape("parscoders",LISTING_URL,"parscoders.com",r"/project/[^/]+",limit,max_days)
