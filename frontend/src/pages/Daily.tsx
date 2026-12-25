import { useMemo, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, Bar } from "../components/ui";
import { CATEGORY_TONE, categoryIcon, dayNumber, factFor, moonPhase, photoFor, type FactCategory } from "../lib/daily";

const CATEGORIES: FactCategory[] = ["Astronomy", "Science", "Nature", "Engineering"];

export function Daily() {
  const [offset, setOffset] = useState(0);
  const [shuffle, setShuffle] = useState(0);

  const date = useMemo(() => {
    const today = new Date();
    return new Date(today.getFullYear(), today.getMonth(), today.getDate() + offset);
  }, [offset]);

  // The daily pick is derived from the calendar day, so it is the same page on
  // every device. "Another" moves the seed without pretending the date changed.
  const seed = dayNumber(date) + shuffle * 7919;
  const photo = photoFor(seed);
  const moon = moonPhase(date);
  const isToday = offset === 0;

  return (
    <div className="page daily-page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Live · Daily</p>
          <h1>Aurora Daily</h1>
          <p>A photograph, a few facts and the moon, straight out of the box. Nothing is downloaded.</p>
        </div>
        <div className="page-actions">
          <div className="row" style={{ gap: 4 }}>
            <button className="icon-btn" aria-label="Previous day" onClick={() => setOffset(offset - 1)}>
              <Icon name="chevronLeft" size={17} />
            </button>
            <button className="btn btn-sm" onClick={() => setOffset(0)} disabled={isToday}>
              Today
            </button>
            <button className="icon-btn" aria-label="Next day" onClick={() => setOffset(offset + 1)}>
              <Icon name="chevronRight" size={17} />
            </button>
          </div>
        </div>
      </div>

      <section className="daily-hero">
        <img src={`/wallpapers/${photo.file}.jpg`} alt={photo.title} loading="lazy" />
        <span className="daily-scrim" aria-hidden="true" />
        <div className="daily-hero-body">
          <span className="label">
            {date.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })}
            {shuffle ? " · another" : ""}
          </span>
          <h2>{photo.title}</h2>
          <p className="tiny">
            {photo.credit} · {photo.licence} · bundled with Aurora
          </p>
          <button className="btn btn-sm" onClick={() => setShuffle(shuffle + 1)}>
            <Icon name="refresh" size={14} /> Show another
          </button>
        </div>
      </section>

      <div className="daily-grid">
        {CATEGORIES.map((category) => {
          const fact = factFor(seed, category);
          return (
            <article key={category} className="glass panel daily-card">
              <div className="card-head">
                <div className="row" style={{ gap: 8, alignItems: "center" }}>
                  <span className="daily-ico" style={{ color: CATEGORY_TONE[category] }}>
                    <Icon name={categoryIcon(category)} size={17} />
                  </span>
                  <span className="label">{category}</span>
                </div>
                <Badge tone="neutral">fact</Badge>
              </div>
              <p className="daily-text">{fact.text}</p>
            </article>
          );
        })}

        <article className="glass panel daily-card daily-moon">
          <div className="card-head">
            <div className="row" style={{ gap: 8, alignItems: "center" }}>
              <span className="daily-ico" style={{ color: "var(--accent-2)" }}>
                <Icon name="moon" size={17} />
              </span>
              <span className="label">Tonight</span>
            </div>
            <Badge tone="accent">{moon.name}</Badge>
          </div>
          <p className="daily-text">
            The Moon is {moon.illumination}% lit, about {moon.age} days into its cycle.
          </p>
          <Bar value={moon.illumination} label="Moon illumination" />
          <p className="tiny faint" style={{ marginTop: 8 }}>
            Calculated on this device from the mean length of a lunar month, anchored on a known new moon. It is a few hours at worst
            from an ephemeris, which is close enough for a glance.
          </p>
        </article>
      </div>

      <p className="tiny faint">
        The photograph and facts are part of the interface, not a feed: they are chosen by the date and stored locally. Credits for every
        bundled photograph live in <span className="mono">frontend/public/wallpapers/CREDITS.md</span>.
      </p>
    </div>
  );
}
