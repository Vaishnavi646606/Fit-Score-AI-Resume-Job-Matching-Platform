import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import styles from './Login.module.css'
import { API_URL, TOKEN_KEY } from '../auth'

export default function Login() {
  const navigate = useNavigate()
  const [mode, setMode] = useState('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [name, setName] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    if (!email) { setError('Please enter your email'); return }
    if (!password) { setError('Please enter your password'); return }
    if (mode === 'register' && !name) { setError('Please enter your name'); return }
    if (password.length < 6) { setError('Password must be at least 6 characters'); return }

    setLoading(true)
    try {
      const endpoint = mode === 'login' ? '/auth/login' : '/auth/register'
      const body = mode === 'login' ? { email, password } : { email, password, name }
      const res = await fetch(`${API_URL}${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      let data = {}
      try {
        data = await res.json()
      } catch {
        data = {}
      }
      if (!res.ok) {
        setError(data.message || data.error || 'Something went wrong')
        return
      }
      localStorage.setItem(TOKEN_KEY, data.token)
      const fituser = {
        ...data.user,
        plan: data.user?.plan || 'free',
        analyses_left: data.user?.analyses_left ?? 10,
      }
      localStorage.setItem('fituser', JSON.stringify(fituser))
      navigate('/upload')
    } catch {
      setError('Server error. Please try again.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className={styles.page}>
      <Link to="/" className={styles.logo}>
        <span className={styles.dot} /> FitScore
      </Link>

      <div className={styles.box}>
        <div className={styles.tabs}>
          <button
            type="button"
            className={mode === 'login' ? styles.tabActive : styles.tab}
            onClick={() => { setMode('login'); setError('') }}
          >Sign In</button>
          <button
            type="button"
            className={mode === 'register' ? styles.tabActive : styles.tab}
            onClick={() => { setMode('register'); setError('') }}
          >Create Account</button>
        </div>

        <h2 className={styles.title}>
          {mode === 'login' ? 'Welcome back' : 'Get started free'}
        </h2>
        <p className={styles.sub}>
          {mode === 'login'
            ? 'Sign in to access your resume history and reports.'
            : 'Create an account to save your analyses and track progress.'}
        </p>

        <form className={styles.form} onSubmit={handleSubmit}>
          {mode === 'register' && (
            <div className={styles.field}>
              <label className={styles.label}>Full Name</label>
              <input
                className={styles.input}
                type="text"
                placeholder="Your name"
                value={name}
                onChange={e => setName(e.target.value)}
              />
            </div>
          )}
          <div className={styles.field}>
            <label className={styles.label}>Email</label>
            <input
              className={styles.input}
              type="email"
              placeholder="you@email.com"
              value={email}
              onChange={e => setEmail(e.target.value)}
            />
          </div>
          <div className={styles.field}>
            <label className={styles.label}>Password</label>
            <input
              className={styles.input}
              type="password"
              placeholder="••••••••"
              value={password}
              onChange={e => setPassword(e.target.value)}
            />
          </div>
          {error && (
            <div style={{
              background: 'rgba(255,101,132,0.1)',
              border: '1px solid rgba(255,101,132,0.3)',
              borderRadius: '8px',
              padding: '10px 14px',
              fontSize: '13px',
              color: '#ff6584',
              marginBottom: '4px',
            }}>
              {error}
            </div>
          )}
          <button
            className={`btn-primary ${styles.submitBtn}`}
            type="submit"
            disabled={loading}
          >
            {loading ? 'Please wait...' : mode === 'login' ? 'Sign In →' : 'Create Account →'}
          </button>
        </form>

        <div className={styles.divider}><span>or continue with</span></div>

        <div className={styles.oauthRow}>
          <button
            className={styles.oauthBtn}
            onClick={() => {
              window.location.href = `${API_URL}/auth/google`
            }}
          >
            Continue with Google
          </button>

          <button
            className={styles.oauthBtn}
            onClick={() => {
              window.location.href = `${API_URL}/auth/github`
            }}
          >
            Continue with GitHub
          </button>
        </div>
      </div>
    </div>
  )
}
