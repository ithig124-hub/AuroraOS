# Bundled theme photography

Every theme in `frontend/src/lib/themes.ts` names one of these files. They are
bundled locally; Aurora never fetches them at runtime. Each file is a
1920 × 1200 JPEG cropped to 16:10 and re-encoded for size.

The first six photographs come from [Unsplash](https://unsplash.com) under the
[Unsplash License](https://unsplash.com/license), which permits free commercial
and non-commercial use without attribution.

| File | Theme | Source |
| --- | --- | --- |
| `aurora.jpg` | Forest Aurora | https://images.unsplash.com/photo-1483347756197-71ef80e95f73 |
| `midnight.jpg` | Midnight Space | https://images.unsplash.com/photo-1419242902214-272b3f66ee7a |
| `ocean.jpg` | Ocean Glow | https://images.unsplash.com/photo-1471922694854-ff1b63b20054 |
| `mist.jpg` | Mountain Mist | https://images.unsplash.com/photo-1483728642387-6c3bdd6c93e5 |
| `moss.jpg` | Moss Green | https://images.unsplash.com/photo-1441974231531-c6227db76b6e |
| `violet.jpg` | Cosmic Violet | https://images.unsplash.com/photo-1519681393784-d120267933ba |

The remaining photographs come from [Wikimedia Commons](https://commons.wikimedia.org)
and keep the licence they were published under. Cropping and resizing is the
only modification; the credited author keeps all rights in the photograph.

| File | Theme | Photograph | Author | Licence |
| --- | --- | --- | --- | --- |
| `ember.jpg` | Ember Ridge | [Bei Hai park sunset, Beijing, China](https://commons.wikimedia.org/wiki/File:Bei_Hai_park_sunset,_Beijing,_China.jpg) | cattan2011 | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) |
| `autumn.jpg` | Autumn Gold | [Autumn-red-maple-leaves-lake-reflection](https://commons.wikimedia.org/wiki/File:Autumn-red-maple-leaves-lake-reflection_-_West_Virginia_-_ForestWander.jpg) | ForestWander | [CC BY-SA 3.0 US](https://creativecommons.org/licenses/by-sa/3.0/us/) |
| `neon.jpg` | Neon Nights | [A busy city street at night with cars and a parked taxi](https://commons.wikimedia.org/wiki/File:A_busy_city_street_at_night_with_cars_and_a_parked_taxi_illuminated_by_neon_signs_and_streetlights.jpg) | Pattaya Patrol | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `reef.jpg` | Coral Reef | [Baby Green Sea Turtle](https://commons.wikimedia.org/wiki/File:Baby_Green_Sea_Turtle._(11180225963).jpg) | Bernard Spragg | [CC0](https://creativecommons.org/publicdomain/zero/1.0/) |
| `storm.jpg` | Storm Coast | [2010 mavericks competition edit1](https://commons.wikimedia.org/wiki/File:2010_mavericks_competition_edit1.jpg) | Shalom Jacobovitz, derivative work by Brocken Inaglory | [CC BY-SA 2.0](https://creativecommons.org/licenses/by-sa/2.0/) |
| `winter.jpg` | Winter Peak | [Forest and snowy mountain](https://commons.wikimedia.org/wiki/File:Forest_and_snowy_mountain_(Unsplash).jpg) | Bolun Yan | [CC0](https://creativecommons.org/publicdomain/zero/1.0/) |
| `rosedusk.jpg` | Rose Dusk | [Colorful sky with orange and pink clouds…](https://commons.wikimedia.org/wiki/File:Colorful_sky_with_orange_and_pink_clouds_reflecting_in_the_water_of_a_paddy_field_at_dusk_in_Don_Det_Laos.jpg) | Basile Morin | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dawn.jpg` | Golden Dawn | [Beauty in a sunrise](https://commons.wikimedia.org/wiki/File:Beauty_in_a_sunrise(explored)_-_Flickr_-_scott1346.jpg) | scott1346 | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) |
| `dune.jpg` | Desert Dune | [Dunes, Désert du Thar](https://commons.wikimedia.org/wiki/File:Dunes,_D%C3%A9sert_du_Thar.jpg) | Clément Bardot | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `canyon.jpg` | Canyon Red | [Red Rock Canyon California, September 2016](https://commons.wikimedia.org/wiki/File:Red_Rock_Canyon_California_September_2016_003.jpg) | King of Hearts | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `meadow.jpg` | Poppy Meadow | [Field of Iceland poppies near Cheomseongdae](https://commons.wikimedia.org/wiki/File:Field_of_Iceland_poppies_in_the_flower_garden_near_Cheomseongdae_Observatory_in_Gyeongju_South_Korea.jpg) | Basile Morin | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `lavender.jpg` | Lavender Fields | [Lavender-Field-Suffolk-2010](https://commons.wikimedia.org/wiki/File:Lavender-Field-Suffolk-2010.jpg) | Acediscovery | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| `leaves.jpg` | Fallen Leaves | [Autumn Leaves - Caversham Court](https://commons.wikimedia.org/wiki/File:Autumn_Leaves_-_Caversham_Court_-_Reading.jpg) | Sumitsurai | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `arctic.jpg` | Arctic Still | [Creek and forest at Lake Louise in Banff](https://commons.wikimedia.org/wiki/File:Creek_and_forest_at_Lake_Louise_in_Banff.jpg) | Rschroeder1985 | [CC0](https://creativecommons.org/publicdomain/zero/1.0/) |
| `fog.jpg` | Misty Pines | [Beech forest in fog, Ehrenbach](https://commons.wikimedia.org/wiki/File:Beech_forest_in_fog,_Ehrenbach.jpg) | Gerda Arendt | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |

To replace a photograph, drop a new JPEG with the same name into this folder
and rebuild the frontend (`npm run build`). If you add a theme, add its file
here and to the table above so the licence stays traceable.
