import { Link } from '../../lib/router'
import { useApp } from '../../state/AppState'
import { BrandMark } from './Brand'

export function Footer() {
  const { user } = useApp()
  return (
    <footer className="site-footer">
      <div className="container footer-grid">
        <div className="footer-brand">
          <div className="footer-logo"><BrandMark size={28} /><span>CampusPulse</span></div>
          <p>Lost and found for your campus. Report an item, get matched, and return it through a private, verified claim.</p>
        </div>
        <nav aria-label="Product" className="footer-col">
          <h2>Use CampusPulse</h2>
          <Link to="/browse">Browse reports</Link>
          <Link to="/report/lost">Report a lost item</Link>
          <Link to="/report/found">Report a found item</Link>
        </nav>
        <nav aria-label="Learn" className="footer-col">
          <h2>How it works</h2>
          <Link to="/#how-it-works">The four steps</Link>
          <Link to="/#matching">How matching works</Link>
          <Link to="/#privacy">Privacy and verified claims</Link>
        </nav>
        <nav aria-label="Account" className="footer-col">
          <h2>Account</h2>
          {user ? (
            <>
              <Link to="/my">My reports and claims</Link>
              <Link to="/notifications">Notifications</Link>
            </>
          ) : (
            <>
              <Link to="/login">Sign in</Link>
              <Link to="/register">Create an account</Link>
            </>
          )}
        </nav>
      </div>
      <div className="container footer-base">
        <span>© {new Date().getFullYear()} CampusPulse</span>
        <span>Verification answers are stored as one-way hashes and never shown.</span>
      </div>
    </footer>
  )
}
