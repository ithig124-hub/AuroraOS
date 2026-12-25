/** The content behind Aurora Daily.
 *
 * Everything here ships with the interface: the photographs are the ones the
 * themes already bundle, and the facts are a fixed list. That is deliberate —
 * a daily panel that needs an internet connection stops being daily the moment
 * the connection does, and Aurora's own screens are not allowed to phone home.
 * The pick is derived from the date, so it changes at local midnight and the
 * same day gives the same page on every device.
 */

export type FactCategory = "Astronomy" | "Science" | "Nature" | "Engineering";

export type Fact = { category: FactCategory; text: string };

export type Photo = { file: string; title: string; credit: string; licence: string };

/** Bundled photography, with the credit each licence requires. */
export const PHOTOS: Photo[] = [
  { file: "aurora", title: "Aurora over a forest", credit: "Unsplash", licence: "Unsplash License" },
  { file: "midnight", title: "The Milky Way", credit: "Unsplash", licence: "Unsplash License" },
  { file: "ocean", title: "Ocean swell", credit: "Unsplash", licence: "Unsplash License" },
  { file: "mist", title: "Mountain mist", credit: "Unsplash", licence: "Unsplash License" },
  { file: "moss", title: "Forest floor", credit: "Unsplash", licence: "Unsplash License" },
  { file: "violet", title: "Night sky over pines", credit: "Unsplash", licence: "Unsplash License" },
  { file: "arctic", title: "Creek and forest at Lake Louise, Banff", credit: "Rschroeder1985", licence: "CC0" },
  { file: "autumn", title: "Autumn leaves reflected in a lake, West Virginia", credit: "ForestWander", licence: "CC BY-SA 3.0 US" },
  { file: "canyon", title: "Red Rock Canyon, California", credit: "King of Hearts", licence: "CC BY-SA 4.0" },
  { file: "dawn", title: "Sunrise", credit: "scott1346", licence: "CC BY 2.0" },
  { file: "dune", title: "Dunes in the Thar Desert", credit: "Clément Bardot", licence: "CC BY-SA 4.0" },
  { file: "ember", title: "Sunset at Bei Hai park, Beijing", credit: "cattan2011", licence: "CC BY 2.0" },
  { file: "fog", title: "Beech forest in fog, Ehrenbach", credit: "Gerda Arendt", licence: "CC BY-SA 4.0" },
  { file: "lavender", title: "Lavender fields, Suffolk", credit: "Acediscovery", licence: "CC BY 4.0" },
  { file: "leaves", title: "Autumn leaves at Caversham Court, Reading", credit: "Sumitsurai", licence: "CC BY-SA 4.0" },
  { file: "meadow", title: "Iceland poppies near Cheomseongdae, Gyeongju", credit: "Basile Morin", licence: "CC BY-SA 4.0" },
  { file: "reef", title: "A young green sea turtle", credit: "Bernard Spragg", licence: "CC0" },
  { file: "rosedusk", title: "Dusk over a paddy field in Don Det, Laos", credit: "Basile Morin", licence: "CC BY-SA 4.0" },
  { file: "storm", title: "Mavericks, California", credit: "Shalom Jacobovitz", licence: "CC BY-SA 2.0" },
  { file: "winter", title: "Forest and snowy mountain", credit: "Bolun Yan", licence: "CC0" },
];

export const FACTS: Fact[] = [
  { category: "Astronomy", text: "A day on Venus lasts about 243 Earth days, which is longer than its year of roughly 225 days." },
  { category: "Astronomy", text: "Sunlight takes about 8 minutes and 20 seconds to reach Earth." },
  { category: "Astronomy", text: "Jupiter's Great Red Spot is a storm wider than Earth and has been watched for at least two centuries." },
  { category: "Astronomy", text: "Andromeda, the nearest large galaxy to ours, is about 2.5 million light-years away." },
  { category: "Astronomy", text: "Saturn's rings are mostly water ice, and in most places they are only tens of metres thick." },
  { category: "Astronomy", text: "A neutron star can spin hundreds of times a second, and a teaspoon of its material would weigh billions of tonnes." },
  { category: "Astronomy", text: "The Moon keeps the same face towards us because it turns exactly once per orbit — a state called tidal locking." },
  { category: "Astronomy", text: "The sky is blue because air scatters short blue wavelengths more than long red ones; at sunset the light crosses more air, so the reds survive." },
  { category: "Astronomy", text: "Olympus Mons on Mars rises about 22 kilometres, making it the tallest known volcano in the Solar System." },
  { category: "Astronomy", text: "The International Space Station orbits Earth about every 90 minutes, so its crew sees roughly 16 sunrises a day." },

  { category: "Science", text: "Water is densest at about 4 °C, which is why a lake freezes from the surface down rather than from the bottom up." },
  { category: "Science", text: "The speed of light in a vacuum is 299,792,458 metres per second, and that value is exact by definition." },
  { category: "Science", text: "Diamond and graphite are both pure carbon; only the arrangement of the atoms differs." },
  { category: "Science", text: "Sound travels at about 343 metres per second in air at 20 °C, and around 1,480 metres per second in water." },
  { category: "Science", text: "Absolute zero is 0 kelvin, or −273.15 °C, and it is a limit rather than a temperature anything can reach." },
  { category: "Science", text: "Glass is an amorphous solid: it cooled without forming a crystal lattice, which is not the same as being a slow liquid." },
  { category: "Science", text: "Earth's magnetic field comes from the motion of molten iron in its outer core, not from a magnet at the centre." },
  { category: "Science", text: "Salt lowers the freezing point of water, which is why it clears ice from a road." },
  { category: "Science", text: "A red blood cell circulates for about 120 days before it is broken down and its iron reused." },
  { category: "Science", text: "A single photon of visible light carries only a few electron-volts — enough to tickle a retina, not enough to break most chemical bonds." },

  { category: "Nature", text: "Mosses have no roots: they take up water through their leaves and hold it like a sponge." },
  { category: "Nature", text: "Honeybees report the direction and distance of flowers with a waggle dance performed in the dark of the hive." },
  { category: "Nature", text: "Coral reefs cover under one percent of the sea floor but shelter roughly a quarter of all marine species." },
  { category: "Nature", text: "Ferns reproduce with spores rather than seeds, which is why they can colonise a damp wall so quickly." },
  { category: "Nature", text: "A mature beech tree can move hundreds of litres of water from soil to air on a hot day." },
  { category: "Nature", text: "Migrating birds steer by the Sun, the stars and Earth's magnetic field, and can recalibrate when the sky is overcast." },
  { category: "Nature", text: "Bamboo is a grass, and some species can grow close to a metre in a single day." },
  { category: "Nature", text: "A single oak can support hundreds of insect species, which is why it is often called a habitat tree." },
  { category: "Nature", text: "Trees and fungi trade: fungal threads deliver water and minerals, and receive sugars the tree made." },
  { category: "Nature", text: "Owls fly almost silently because the leading edge of their wing feathers breaks up the turbulence that makes noise." },

  { category: "Engineering", text: "The Eiffel Tower was assembled from prefabricated iron pieces in a little over two years, finishing in 1889." },
  { category: "Engineering", text: "The QWERTY keyboard layout comes from 1870s typewriters, where it helped keep the mechanical bars from jamming." },
  { category: "Engineering", text: "Each main cable of the Golden Gate Bridge is spun from thousands of individual steel wires." },
  { category: "Engineering", text: "A hard drive's read head flies a few nanometres above the platter, which is why the case is sealed against dust." },
  { category: "Engineering", text: "Wi-Fi and Bluetooth both use the 2.4 GHz band, which is why a busy microwave or a crowded flat can slow both down." },
  { category: "Engineering", text: "The first web page was published in 1991, and the technology was deliberately given away without a licence fee." },
  { category: "Engineering", text: "USB-C can carry data and power over one cable, and newer versions of the standard allow up to 240 watts." },
  { category: "Engineering", text: "Concrete keeps hardening for years, because the cement continues to react with water and carbon dioxide." },
  { category: "Engineering", text: "A board like the Orange Pi Zero 3 runs a complete Linux system on a handful of watts, with 2 GB of RAM shared between everything." },
  { category: "Engineering", text: "Undersea cables carry almost all intercontinental internet traffic; satellites carry a small fraction of it." },
];

export const CATEGORY_TONE: Record<FactCategory, string> = {
  Astronomy: "var(--accent-2)",
  Science: "var(--accent)",
  Nature: "var(--ok)",
  Engineering: "var(--warn)",
};

const CATEGORY_ICON = {
  Astronomy: "observatory",
  Science: "droplet",
  Nature: "nature",
  Engineering: "cpu",
} as const;

export function categoryIcon(category: FactCategory) {
  return CATEGORY_ICON[category];
}

/** Days since the epoch, in local time: one number per calendar day. */
export function dayNumber(date: Date): number {
  return Math.floor(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / 86_400_000);
}

/** A stable index into a list for a given day, salt and length. */
export function indexFor(day: number, salt: number, length: number): number {
  if (length <= 0) return 0;
  // A small integer hash, so neighbouring days do not walk the list in order.
  let value = (day * 2654435761 + salt * 40503) % 4294967296;
  value = (value ^ (value >>> 15)) * 2246822519;
  value = (value ^ (value >>> 13)) >>> 0;
  return value % length;
}

export function factFor(day: number, category: FactCategory): Fact {
  const list = FACTS.filter((fact) => fact.category === category);
  const salt = category.length * 7 + category.charCodeAt(0);
  return list[indexFor(day, salt, list.length)];
}

export function photoFor(day: number): Photo {
  return PHOTOS[indexFor(day, 99, PHOTOS.length)];
}

export type MoonPhase = { name: string; illumination: number; age: number; fraction: number };

const PHASE_NAMES = [
  "New moon",
  "Waxing crescent",
  "First quarter",
  "Waxing gibbous",
  "Full moon",
  "Waning gibbous",
  "Last quarter",
  "Waning crescent",
];

/** Moon phase from the mean synodic month, anchored on a known new moon.
 *  Good to a few hours, which is plenty for a panel that says "waxing gibbous". */
export function moonPhase(date: Date): MoonPhase {
  const synodic = 29.530588853;
  const knownNewMoon = Date.UTC(2000, 0, 6, 18, 14);
  const days = (date.getTime() - knownNewMoon) / 86_400_000;
  const age = ((days % synodic) + synodic) % synodic;
  const fraction = age / synodic;
  const illumination = Math.round(((1 - Math.cos(2 * Math.PI * fraction)) / 2) * 100);
  const name = PHASE_NAMES[Math.floor(fraction * 8 + 0.5) % 8];
  return { name, illumination, age: Math.round(age * 10) / 10, fraction };
}
