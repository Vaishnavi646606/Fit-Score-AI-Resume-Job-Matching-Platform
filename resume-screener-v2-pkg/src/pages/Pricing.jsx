import { Link } from 'react-router-dom'
import Navbar from '../components/Navbar'

export default function Pricing() {
  return (
    <div style={{ minHeight: '100vh' }}>
      <Navbar />
      <div style={{ maxWidth: 640, margin: '0 auto', padding: '160px 24px', textAlign: 'center' }}>
        <h1 style={{ fontSize: 38, fontWeight: 800, letterSpacing: -1, marginBottom: 14 }}>
          Pricing is coming soon
        </h1>
        <p style={{ color: 'var(--text2)', fontSize: 16, marginBottom: 28 }}>
          Plans and upgrades are not open yet. You can keep using the free analyses now.
        </p>
        <Link to="/upload" className="btn-primary" style={{ padding: '14px 32px' }}>
          Analyze a Resume →
        </Link>
      </div>
    </div>
  )
}
