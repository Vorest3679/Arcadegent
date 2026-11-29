-- Overseas region ids can be Wikidata identifiers longer than 12 characters.
-- Store region codes as text now that the catalog is global.

alter table arcade_shops alter column province_code type text;
alter table arcade_shops alter column city_code type text;
alter table arcade_shops alter column county_code type text;
