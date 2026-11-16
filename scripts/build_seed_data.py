"""Create the versioned starter catalog. Coordinates are approximate map pins."""
import json
from pathlib import Path

# id, name, category, neighborhood, lat, lon, visit minutes, cost estimate, tags, source, step_free, stairs, notes
rows = [
("edinburgh-castle","Edinburgh Castle","historic","Old Town",55.9486,-3.1999,120,22.50,["history","landmarks","views"],"https://www.edinburghcastle.scot/plan-your-visit/access-guide/",False,False,"Steep cobbled route; mobility vehicle/manual wheelchairs are available; some areas involve steps. Check the access guide carefully."),
("national-museum-scotland","National Museum of Scotland","museum","Southside",55.9469,-3.1890,120,0.0,["history","culture","science","family"],"https://www.nms.ac.uk/national-museum-of-scotland/plan-your-visit",True,True,"Official visitor information describes lifts and ramps, wheelchair loans and seating. Holiday hours can differ."),
("scottish-national-gallery","Scottish National Gallery","museum","City Centre",55.9509,-3.1966,90,0.0,["art","culture","history"],"https://www.nationalgalleries.org/visit/accessibility",True,True,"National Galleries say the National, Portrait and Modern galleries have lifts and step-free access."),
("national-portrait-gallery","Scottish National Portrait Gallery","museum","New Town",55.9560,-3.1910,90,0.0,["art","culture","history"],"https://www.nationalgalleries.org/visit/accessibility",True,True,"National Galleries say the National, Portrait and Modern galleries have lifts and step-free access."),
("modern-one","Scottish National Gallery of Modern Art (Modern One)","museum","West End",55.9491,-3.2157,90,0.0,["art","culture"],"https://www.nationalgalleries.org/visit/accessibility",True,True,"National Galleries say the National, Portrait and Modern galleries have lifts and step-free access."),
("modern-two","Scottish National Gallery of Modern Art (Modern Two)","museum","West End",55.9494,-3.2177,75,0.0,["art","culture"],"https://www.nationalgalleries.org/visit/accessibility",True,True,"National Galleries say the National, Portrait and Modern galleries have lifts and step-free access."),
("palace-holyroodhouse","Palace of Holyroodhouse","historic","Holyrood",55.9525,-3.1722,100,20.00,["history","royalty","culture"],"https://www.rct.uk/visit/palace-of-holyroodhouse",None,None,"Check official access and opening information for the selected date."),
("royal-yacht-britannia","The Royal Yacht Britannia","museum","Leith",55.9826,-3.1775,120,20.50,["history","maritime","culture"],"https://www.royalyachtbritannia.co.uk/",None,None,"Check official access and opening information for the selected date."),
("royal-botanic-garden","Royal Botanic Garden Edinburgh","garden","Stockbridge",55.9660,-3.2092,100,0.0,["nature","scenery","gardens"],"https://www.rbge.org.uk/visit/royal-botanic-garden-edinburgh/",None,None,"Outdoor grounds; glasshouses may have separate opening times and charges."),
("camera-obscura","Camera Obscura & World of Illusions","attraction","Old Town",55.9484,-3.1956,90,22.00,["family","science","views"],"https://www.camera-obscura.co.uk/",None,None,"Check access details: the building has multiple floors and may involve stairs/lifts."),
("mary-kings-close","The Real Mary King's Close","tour","Old Town",55.9503,-3.1906,75,25.00,["history","tour","culture"],"https://www.realmarykingsclose.com/",None,None,"Historic underground tour; confirm access suitability with the venue before booking."),
("dynamic-earth","Dynamic Earth","museum","Holyrood",55.9502,-3.1740,100,19.00,["science","family","nature"],"https://dynamicearth.org.uk/",None,None,"Check official access, exhibits and ticket times before visiting."),
("holyrood-park","Holyrood Park","park","Holyrood",55.9446,-3.1611,90,0.0,["nature","scenery","walking"],"https://www.edinburgh.gov.uk/parks-green-spaces/holyrood-park",None,None,"Large open park with uneven terrain; choose a route suitable for the group's mobility."),
("arthurs-seat","Arthur's Seat","outdoors","Holyrood",55.9440,-3.1615,150,0.0,["nature","scenery","hiking"],"https://www.visitscotland.com/places-to-go/edinburgh/things-to-do",False,False,"Steep and uneven hill walk; do not schedule for users with step-free or restricted-walking requirements."),
("calton-hill","Calton Hill","viewpoint","New Town",55.9553,-3.1827,45,0.0,["views","scenery","photography"],"https://edinburgh.org/",None,None,"Some approach routes include slopes and steps; verify route accessibility."),
("scott-monument","Scott Monument","landmark","City Centre",55.9523,-3.1933,45,9.00,["history","landmarks","views"],"https://www.edinburgh.gov.uk/",False,False,"Climb involves a narrow spiral staircase; unsuitable for step-free requirements."),
("greyfriars-kirkyard","Greyfriars Kirkyard","historic","Old Town",55.9469,-3.1913,35,0.0,["history","culture","walking"],"https://edinburgh.org/",None,None,"Historic outdoor site; surfaces may be uneven."),
("st-giles","St Giles' Cathedral","historic","Old Town",55.9497,-3.1909,35,0.0,["history","architecture","culture"],"https://www.stgilescathedral.org.uk/",None,None,"Check service times, visitor access and current opening information."),
("royal-mile","Royal Mile","street","Old Town",55.9515,-3.1865,75,0.0,["history","shopping","culture","walking"],"https://edinburgh.org/",None,None,"Historic street has cobbles, gradients and busy pedestrian sections."),
("dean-village","Dean Village","neighborhood","West End",55.9534,-3.2139,45,0.0,["scenery","photography","history"],"https://edinburgh.org/",None,None,"Riverside paths and steep streets; route accessibility varies."),
("water-of-leith","Water of Leith Walkway (Dean Village section)","walk","West End",55.9540,-3.2190,60,0.0,["nature","scenery","walking"],"https://www.waterofleith.org.uk/",None,None,"Path conditions vary; check the selected section and current closures."),
("princes-street-gardens","Princes Street Gardens","park","City Centre",55.9512,-3.1970,45,0.0,["nature","scenery","relaxation"],"https://www.edinburgh.gov.uk/parks-green-spaces",None,None,"Outdoor public gardens; entrances and paths include gradients."),
("meadows","The Meadows","park","Southside",55.9407,-3.1880,45,0.0,["nature","relaxation","walking"],"https://www.edinburgh.gov.uk/parks-green-spaces",None,None,"Open public park; access depends on entrance and path conditions."),
("scottish-parliament","Scottish Parliament","landmark","Holyrood",55.9523,-3.1743,60,0.0,["architecture","politics","culture"],"https://www.parliament.scot/visit",None,None,"Visitor access and tours can require advance booking and security checks."),
("surgeons-hall","Surgeons' Hall Museums","museum","Southside",55.9468,-3.1883,75,10.00,["history","science","medicine"],"https://museum.rcsed.ac.uk/",None,None,"Check current access details and age suitability."),
("museum-edinburgh","Museum of Edinburgh","museum","Old Town",55.9509,-3.1839,60,0.0,["history","culture"],"https://www.edinburghmuseums.org.uk/venue/museum-edinburgh",None,None,"Check opening times and access arrangements for the selected date."),
("peoples-story","The People's Story Museum","museum","Old Town",55.9519,-3.1811,50,0.0,["history","culture"],"https://www.edinburghmuseums.org.uk/venue/peoples-story-museum",None,None,"Check opening times and access arrangements for the selected date."),
("writers-museum","The Writers' Museum","museum","Old Town",55.9496,-3.1935,45,0.0,["literature","history","culture"],"https://www.edinburghmuseums.org.uk/venue/writers-museum",None,None,"Historic building; check stair/lift arrangements."),
("museum-on-mound","Museum on the Mound","museum","Old Town",55.9502,-3.1938,50,0.0,["history","finance","culture"],"https://www.museumonthemound.com/",None,None,"Check current opening dates and accessibility information."),
("john-knox-house","John Knox House","historic","Old Town",55.9504,-3.1845,40,7.50,["history","architecture"],"https://www.tron.co.uk/john-knox-house/",None,None,"Historic house; check stairs and current visitor arrangements."),
("gladstones-land","Gladstone's Land","historic","Old Town",55.9490,-3.1940,50,12.00,["history","architecture"],"https://www.nts.org.uk/visit/places/gladstones-land",None,None,"Historic building; check access, guided tour availability and hours."),
("st-cecilias-hall","St Cecilia's Hall","museum","Old Town",55.9497,-3.1873,45,0.0,["music","culture","history"],"https://www.ed.ac.uk/information-services/students/edinburgh-museums/st-cecilias-hall",None,None,"Check current opening dates, exhibitions and access."),
("georgian-house","The Georgian House","historic","New Town",55.9537,-3.2052,60,12.00,["history","architecture","culture"],"https://www.nts.org.uk/visit/places/the-georgian-house",None,None,"Historic townhouse; verify stairs/lift arrangements."),
("royal-observatory","Royal Observatory Edinburgh Visitor Centre","science","Blackford",55.9234,-3.1873,60,None,["science","astronomy","views"],"https://www.roe.ac.uk/",None,None,"Public access may be limited; confirm visitor opening before including."),
("portobello-beach","Portobello Beach","beach","Portobello",55.9514,-3.1112,75,0.0,["nature","scenery","relaxation"],"https://edinburgh.org/",None,None,"Promenade access is easier than soft sand; check tide and weather."),
("leith-shore","The Shore, Leith","neighborhood","Leith",55.9764,-3.1720,60,0.0,["food","waterfront","photography"],"https://edinburgh.org/",None,None,"Waterfront area with restaurants and walking routes."),
("ocean-terminal","Ocean Terminal","shopping","Leith",55.9825,-3.1770,60,0.0,["shopping","family","food"],"https://oceanterminal.com/",None,None,"Shopping centre; check current tenant and visitor hours."),
("cramond-beach","Cramond Beach","beach","Cramond",55.9771,-3.3020,75,0.0,["nature","scenery","photography"],"https://edinburgh.org/",None,None,"Check tide times before considering the causeway to Cramond Island; never cross when unsafe."),
("lauriston-castle","Lauriston Castle","historic","Silverknowes",55.9714,-3.2572,90,None,["history","gardens","architecture"],"https://www.edinburgh.gov.uk/lauriston-castle",None,None,"Check guided-tour availability, grounds access and opening times."),
("craigmillar-castle","Craigmillar Castle","historic","Craigmillar",55.9276,-3.1396,90,7.50,["history","architecture","views"],"https://www.historicenvironment.scot/visit-a-place/places/craigmillar-castle/",None,None,"Historic ruins with uneven surfaces and stairs; verify access suitability."),
("blackford-hill","Blackford Hill and Hermitage of Braid","outdoors","Southside",55.9220,-3.1870,90,0.0,["nature","scenery","hiking"],"https://www.edinburgh.gov.uk/parks-green-spaces",False,False,"Hill paths can be steep and uneven; not suitable for all mobility needs."),
("duddingston-loch","Duddingston Loch","nature","Duddingston",55.9410,-3.1520,60,0.0,["nature","birdwatching","scenery"],"https://www.rspb.org.uk/",None,None,"Nature reserve paths; check path condition and access before visiting."),
("scotch-whisky-experience","The Scotch Whisky Experience","tour","Old Town",55.9485,-3.1968,75,23.00,["culture","food","tour"],"https://www.scotchwhiskyexperience.co.uk/",None,None,"Check tour times, group availability and access information."),
("edinburgh-zoo","Edinburgh Zoo","zoo","Corstorphine",55.9410,-3.2694,180,27.00,["animals","family","nature"],"https://www.edinburghzoo.org.uk/",None,None,"Large site with slopes; check access guide and seasonal hours."),
("gilmerton-cove","Gilmerton Cove","tour","Gilmerton",55.9108,-3.1435,60,12.50,["history","mystery","tour"],"https://www.gilmertoncove.org.uk/",False,False,"Underground historic site with restricted access; verify physical suitability before booking."),
("museum-childhood","Museum of Childhood","museum","Old Town",55.9502,-3.1852,45,0.0,["family","history","culture"],"https://www.edinburghmuseums.org.uk/venue/museum-childhood",None,None,"Check current opening times and access arrangements."),
("grassmarket","Grassmarket","neighborhood","Old Town",55.9476,-3.1960,45,0.0,["food","shopping","history","photography"],"https://edinburgh.org/",None,None,"Historic square with cobbles and slopes."),
("victoria-street","Victoria Street","street","Old Town",55.9486,-3.1934,35,0.0,["shopping","photography","food"],"https://edinburgh.org/",None,None,"Steep curved street with cobbles and busy pavements."),
("museum-fire","Museum of Scottish Fire Heritage","museum","Old Town",55.9491,-3.1886,45,0.0,["history","family","culture"],"https://www.firemuseum.scot/",None,None,"Check opening days, entry arrangements and access details."),
]

places = []
for r in rows:
    pid,name,category,hood,lat,lon,duration,cost,tags,source,step_free,stairs,notes = r
    place = {
        "id": pid, "name": name, "category": category, "neighborhood": hood,
        "latitude": lat, "longitude": lon, "visit_duration_minutes": duration,
        "entry_cost_per_person_gbp": cost, "tags": tags,
        "source_url": source, "opening_hours": None,
        "opening_hours_status": "unverified", "opening_hours_last_checked": None,
        "accessibility": {
            "step_free_access": step_free,
            "wheelchair_access": step_free,
            "stairs_avoidable": stairs,
            "seating_available": None, "hearing_loop": None,
            "visual_support": None, "quiet_space": None,
            "notes": notes,
            "verification_source": source if step_free is not None else None,
            "last_verified": "2026-11-14" if step_free is not None else None
        },
        "cost_confidence": "known_free_or_estimate" if cost is not None else "unknown",
        "catalog_status": "curated_seed",
    }
    if pid == "national-museum-scotland":
        place["opening_hours"] = {d: ["10:00", "17:00"] for d in ["monday","tuesday","wednesday","thursday","friday","saturday","sunday"]}
        place["opening_hours_status"] = "official_base_schedule"
        place["opening_hours_last_checked"] = "2026-11-14"
        place["accessibility"].update({"seating_available": True, "hearing_loop": True, "visual_support": True})
    if pid in {"scottish-national-gallery", "national-portrait-gallery", "modern-one", "modern-two"}:
        place["accessibility"].update({"seating_available": True})
    places.append(place)

out = Path(__file__).resolve().parents[1] / "app" / "data" / "edinburgh_places.json"
out.write_text(json.dumps({"city":"Edinburgh", "currency":"GBP", "catalog_version":"0.1.0", "places":places}, indent=2), encoding="utf-8")
print(f"Wrote {len(places)} Edinburgh places to {out}")
