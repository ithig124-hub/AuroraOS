/**
 * The photographic wallpaper layer. The image itself comes from CSS so the
 * ambient background and every theme thumbnail share the same asset without
 * an extra <img> request per element. Photos are bundled in /wallpapers.
 */
export function Scene({ className = "" }: { className?: string }) {
  return <div className={`scene ${className}`} aria-hidden="true" />;
}
