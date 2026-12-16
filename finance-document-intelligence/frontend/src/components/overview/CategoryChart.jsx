import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { prettyLabel } from '../../lib/format.js'

/** Documents per category, drawn from the counts the backend returns. */
export default function CategoryChart({ categories }) {
  const data = categories.map((item) => ({ name: item.label || prettyLabel(item.category), count: item.count }))
  const summary = data.map((item) => `${item.name}: ${item.count}`).join(', ')
  return (
    <div className="chart" role="img" aria-label={`Documents by category. ${summary}`}>
      <ResponsiveContainer width="100%" height={260}>
        <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e3e8f0" />
          <XAxis dataKey="name" interval={0} tickLine={false} axisLine={{ stroke: '#cdd6e4' }} tick={{ fontSize: 12, fill: '#5b6b82' }} />
          <YAxis allowDecimals={false} tickLine={false} axisLine={false} tick={{ fontSize: 12, fill: '#5b6b82' }} />
          <Tooltip cursor={{ fill: '#eff6ff' }} formatter={(value) => [value, 'Documents']} />
          <Bar dataKey="count" fill="#2563eb" radius={[6, 6, 0, 0]} maxBarSize={56} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}
