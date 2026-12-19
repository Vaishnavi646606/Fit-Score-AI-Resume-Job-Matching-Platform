// Mock FitScore API for local UI testing.
// No MongoDB, no Python NLP, no API keys.
// Start with: npm run mock      (listens on http://localhost:5000)

import http from 'node:http'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const PORT = Number(process.env.MOCK_PORT || 5000)
const HERE = path.dirname(fileURLToPath(import.meta.url))

// ---- Test accounts -------------------------------------------------------
const USERS = [
  { id: 'u_demo', name: 'Demo User', email: 'demo@fitscore.dev', password: 'demo1234', plan: 'free', analyses_left: 10 },
  { id: 'u_anshul', name: 'Anshul Chauhan', email: 'anshul@fitscore.dev', password: 'anshul1234', plan: 'plus', analyses_left: 45 },
]

function makeToken(user) {
  return 'mock.' + Buffer.from(JSON.stringify({ id: user.id, email: user.email })).toString('base64url') + '.token'
}

function publicUser(user) {
  const { password, ...rest } = user
  return rest
}

// ---- Skill matching (naive keyword check, good enough for UI tests) -----
const SKILLS = [
  'penetration testing', 'vapt', 'burp suite', 'nmap', 'metasploit', 'kali linux',
  'owasp top 10', 'sql injection', 'xss', 'cors', 'jwt', 'authentication',
  'tcp/ip', 'dns', 'http', 'subnetting', 'routing', 'firewalls', 'packet analysis',
  'aws', 'iam', 'security groups', 'python', 'javascript', 'sql', 'git',
  'siem', 'splunk', 'wireshark', 'kubernetes', 'terraform', 'docker',
  'incident response', 'threat hunting', 'compliance', 'iso 27001', 'soc 2',
]

function readResumeText() {
  const file = path.join(HERE, '..', 'fixtures', 'resume-demo.txt')
  try {
    return fs.readFileSync(file, 'utf8').toLowerCase()
  } catch {
    return ''
  }
}

function analyze(jd) {
  const resume = readResumeText()
  const jdText = String(jd || '').toLowerCase()

  const wanted = SKILLS.filter(s => jdText.includes(s))
  const required = wanted.length ? wanted : SKILLS.slice(0, 8)
  const matched = required.filter(s => resume.includes(s))
  const missing = required.filter(s => !resume.includes(s))

  const skills = required.length ? Math.round((matched.length / required.length) * 100) : 0
  const experience = 72
  const education = 80
  const score = Math.round(skills * 0.6 + experience * 0.25 + education * 0.15)

  const title = (s) => s.replace(/\b\w/g, c => c.toUpperCase())

  return {
    score,
    message: 'Mock analysis. No real NLP was used.',
    plan: 'free',
    analyses_left: 9,
    skillsScore: skills,
    experienceScore: experience,
    educationScore: education,
    score_breakdown: {
      skills_match: skills,
      experience_match: experience,
      education_match: education,
      semantic_similarity: Math.max(20, score - 6),
      tfidf_similarity: Math.max(15, score - 11),
    },
    matchedSkills: matched.map(title),
    missingSkills: missing.map(title),
    suggestions: [
      missing.length
        ? `Add hands-on proof for: ${missing.slice(0, 3).map(title).join(', ')}.`
        : 'Your resume covers every skill named in this job description.',
      'Put a measurable result on each project line (hosts scanned, labs solved, time saved).',
      'Move certifications (CEH v13, CAP v2) to the top of the resume for ATS scans.',
    ],
    keywords: required.slice(0, 8).map(title),
    radarData: [
      { subject: 'Skills', A: skills },
      { subject: 'Experience', A: experience },
      { subject: 'Education', A: education },
      { subject: 'Keywords', A: Math.round(score * 0.95) },
      { subject: 'ATS', A: Math.round(score * 0.88) },
    ],
    llm_explanation: {
      why_fit: [
        'Certifications in demand for this role are present on the resume.',
        `Strong overlap on ${matched.length} of ${required.length} named skills.`,
      ],
      strengths: [
        'Hands-on lab work with Burp Suite and PortSwigger labs.',
        'Networking fundamentals listed with concrete tool names.',
      ],
      missing_skills: missing.map(title),
      resume_improvements: [
        'Add the employer names and dates on one line each.',
        'Quantify the ReconKit pipeline results.',
      ],
      overall_explanation: `Mock summary: checkbox-based skill overlap gives ${skills}% skill match.`,
    },
    jobs: [
      {
        job_id: 'j1', rank: 1, title: 'Junior Penetration Tester',
        company: 'SecureLayer Labs', location: 'Mumbai, India (Hybrid)', source: 'Mock',
        score: Math.min(99, score + 4),
        score_breakdown: { skills_match: skills, semantic_similarity: score, tfidf_similarity: score - 5, experience_match: experience, education_match: education },
        matched_skills: matched.slice(0, 6).map(title),
        missing_skills: missing.slice(0, 3).map(title),
        why_this_score: 'Your VAPT labs and CEH v13 line up with the core duties.',
        applyUrl: 'https://example.com/jobs/1',
      },
      {
        job_id: 'j2', rank: 2, title: 'Security Analyst (SOC L1)',
        company: 'NorthGrid Systems', location: 'Pune, India (On-site)', source: 'Mock',
        score: Math.max(30, score - 9),
        score_breakdown: { skills_match: Math.max(20, skills - 15), semantic_similarity: score - 8, tfidf_similarity: score - 12, experience_match: 60, education_match: education },
        matched_skills: matched.slice(0, 4).map(title),
        missing_skills: missing.slice(0, 4).map(title),
        why_this_score: 'SOC work needs SIEM exposure, which is not on the resume yet.',
        applyUrl: 'https://example.com/jobs/2',
      },
    ],
  }
}

// ---- HTTP plumbing -------------------------------------------------------
const CORS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'Content-Type, Authorization',
  'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
}

function send(res, code, body) {
  const data = JSON.stringify(body)
  res.writeHead(code, { ...CORS, 'Content-Type': 'application/json' })
  res.end(data)
}

function readBody(req) {
  return new Promise(resolve => {
    const chunks = []
    req.on('data', c => chunks.push(c))
    req.on('end', () => resolve(Buffer.concat(chunks)))
  })
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, `http://localhost:${PORT}`)
  const route = req.method + ' ' + url.pathname

  if (req.method === 'OPTIONS') { res.writeHead(204, CORS); return res.end() }

  if (route === 'GET /health') return send(res, 200, { ok: true, mode: 'mock' })

  if (route === 'POST /auth/login' || route === 'POST /auth/register') {
    const body = await readBody(req)
    let data = {}
    try { data = JSON.parse(body.toString() || '{}') } catch { return send(res, 400, { message: 'Invalid JSON body' }) }

    const email = String(data.email || '').trim().toLowerCase()
    const password = String(data.password || '')

    if (route === 'POST /auth/register') {
      if (!email || !password) return send(res, 400, { message: 'Email and password are required' })
      const user = {
        id: 'u_' + email.replace(/[^a-z0-9]/g, ''),
        name: data.name || 'Test User',
        email, plan: 'free', analyses_left: 10,
      }
      return send(res, 201, { token: makeToken(user), user })
    }

    const user = USERS.find(u => u.email === email && u.password === password)
    if (!user) return send(res, 401, { message: 'Invalid email or password' })
    return send(res, 200, { token: makeToken(user), user: publicUser(user) })
  }

  if (route === 'POST /analyze') {
    const body = await readBody(req)
    // The real API takes multipart/form-data; for the mock, scan the raw body
    // for the "jd" field and the uploaded file name.
    const raw = body.toString('latin1')
    const jdStart = raw.indexOf('name="jd"')
    const jd = jdStart === -1 ? '' : raw.slice(jdStart, jdStart + 4000)

    const auth = req.headers.authorization || ''
    if (!auth.startsWith('Bearer mock.')) {
      return send(res, 401, { message: 'Missing or invalid token. Sign in through the mock API.' })
    }
    return send(res, 200, analyze(jd))
  }

  send(res, 404, { message: `No mock route for ${route}` })
})

server.listen(PORT, () => {
  console.log(`Mock FitScore API on http://localhost:${PORT}`)
  console.log('Accounts:')
  for (const u of USERS) console.log(`  ${u.email} / ${u.password}  (${u.plan})`)
})
