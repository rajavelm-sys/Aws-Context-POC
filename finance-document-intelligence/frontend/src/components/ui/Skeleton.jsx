/** A grey placeholder block shown while data loads. */
export default function Skeleton({ width = '100%', height = 16, style }) {
  return <span className="skeleton" style={{ width, height, ...style }} aria-hidden="true" />
}
