import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '');
const TERMINAL = new Set(['completed', 'failed', 'escalated']);

function App() {
  const [message, setMessage] = useState('Where is my order?');
  const [customerId, setCustomerId] = useState('customer_17');
  const [runId, setRunId] = useState('');
  const [status, setStatus] = useState(null);
  const [events, setEvents] = useState([]);
  const [connection, setConnection] = useState('Ready');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const abortRef = useRef(null);

  useEffect(() => () => abortRef.current?.abort(), []);

  async function request(path, options = {}) {
    const response = await fetch(`${API_BASE}${path}`, options);
    if (!response.ok) {
      let detail = `Request failed (${response.status})`;
      try { detail = (await response.json()).detail || detail; } catch { /* Keep status text. */ }
      throw new Error(detail);
    }
    return response;
  }

  async function startRun(event) {
    event.preventDefault();
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setBusy(true); setError(''); setStatus(null); setEvents([]); setRunId('');
    setConnection('Submitting message…');
    try {
      const response = await request('/runs', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message, customer_id: customerId }), signal: controller.signal,
      });
      const receipt = await response.json();
      setRunId(receipt.run_id);
      setConnection('Run queued; connecting…');
      await followRun(receipt.run_id, controller);
    } catch (err) {
      if (!controller.signal.aborted) {
        setError(err.message); setConnection('Could not start run'); setBusy(false);
      }
    }
  }

  async function followRun(id, controller) {
    let cursor = 0;
    let retryDelay = 1000;
    try {
      const snapshot = await (await request(`/runs/${encodeURIComponent(id)}`, { signal: controller.signal })).json();
      setStatus(snapshot);
      while (!controller.signal.aborted) {
        try {
          setConnection('Listening for progress');
          const response = await request(`/runs/${encodeURIComponent(id)}/events`, {
            headers: cursor ? { 'Last-Event-ID': String(cursor) } : {}, signal: controller.signal,
          });
          if (!response.body) throw new Error('This browser cannot read the event stream.');
          const reader = response.body.getReader();
          const decoder = new TextDecoder();
          let buffer = '';
          let fields = {};
          while (!controller.signal.aborted) {
            const { value, done } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split(/\r?\n/);
            buffer = lines.pop() ?? '';
            for (const line of lines) {
              if (line === '') {
                if (fields.data) {
                  const item = JSON.parse(fields.data);
                  if (item.sequence > cursor) {
                    cursor = item.sequence;
                    setEvents((current) => current.some((saved) => saved.sequence === item.sequence) ? current : [...current, item]);
                    const nextStatus = item.type === 'run.started' ? 'running' : item.type.replace('run.', '');
                    setStatus((current) => current ? { ...current, status: nextStatus, result: item.type === 'run.completed' ? item.details : current.result } : current);
                    if (TERMINAL.has(nextStatus)) {
                      setConnection('Run finished'); controller.abort(); break;
                    }
                  }
                }
                fields = {};
              } else if (line.startsWith('data:')) {
                fields.data = `${fields.data || ''}${line.slice(5).trimStart()}`;
              } else if (line.startsWith('retry:')) {
                retryDelay = Math.min(Number(line.slice(6).trim()) || retryDelay, 10000);
              }
            }
          }
          if (controller.signal.aborted) break;
          const latest = await (await request(`/runs/${encodeURIComponent(id)}`, { signal: controller.signal })).json();
          setStatus(latest);
          if (TERMINAL.has(latest.status)) { setConnection('Run finished'); break; }
          setConnection('Reconnecting to saved progress…');
        } catch (err) {
          if (controller.signal.aborted) break;
          setConnection('Connection interrupted; retrying…');
        }
        await new Promise((resolve) => setTimeout(resolve, retryDelay));
        retryDelay = Math.min(retryDelay * 2, 10000);
      }
    } catch (err) {
      if (!controller.signal.aborted) { setError(err.message); setConnection('Could not read run'); }
    } finally {
      if (abortRef.current === controller) { setBusy(false); abortRef.current = null; }
    }
  }

  function stop() {
    abortRef.current?.abort(); setConnection('Stopped'); setBusy(false);
  }

  return (
    <main className="page-shell">
      <header className="topbar"><a className="brand" href="#"><span className="brand-mark">S</span> Support Engine</a><span className="environment"><i /> LOCAL DEVELOPMENT</span></header>
      <section className="intro"><p className="eyebrow">OPERATIONS / RUNS</p><h1>Support run tracker</h1><p className="lede">Send a test message and follow the worker’s progress as it happens.</p></section>
      <section className="tracker-grid">
        <form className="panel connect-panel" onSubmit={startRun}>
          <div className="panel-heading"><div><p className="eyebrow">START A SUPPORT RUN</p><h2>Customer message</h2></div><span className="step-badge">01</span></div>
          <label htmlFor="message">Message</label><textarea id="message" value={message} onChange={(e) => setMessage(e.target.value)} placeholder="What does the customer need help with?" required maxLength={10000} />
          <label htmlFor="customer-id">Customer ID</label><input id="customer-id" value={customerId} onChange={(e) => setCustomerId(e.target.value)} required maxLength={128} />
          <p className="field-note">The local gateway signs the request and keeps credentials on the server.</p>
          <div className="button-row"><button className="primary-button" disabled={busy || !message.trim() || !customerId.trim()}>Start run <span>→</span></button>{busy && <button className="quiet-button" onClick={stop} type="button">Stop tracking</button>}</div>
          {error && <p role="alert" className="error-message">{error}</p>}
        </form>
        <section className="panel status-panel"><div className="panel-heading"><div><p className="eyebrow">CURRENT STATE</p><h2>Run status</h2></div><span className="step-badge">02</span></div>
          {status ? <><div className="status-line"><span className={`status-dot ${status.status}`} /><span className={`status-pill ${status.status}`}>{status.status}</span><span className="live-state"><span className="pulse" />{connection}</span></div><div className="run-meta"><span>RUN ID</span><code>{status.run_id}</code></div><div className="run-meta"><span>CREATED</span><time>{new Date(status.created_at).toLocaleString()}</time></div>
            {status.result && <div className="result-card"><span className="eyebrow">WORKER RESPONSE</span><p>{status.result.response}</p>{status.result.order && <div className="order-details"><span>{status.result.order.order_id}</span><span>{status.result.order.status}</span><span>ETA {status.result.order.estimated_delivery}</span></div>}</div>}
          </> : <div className="empty-state"><div className="empty-icon">↗</div><p>Start a run to see its status here.</p></div>}
        </section>
      </section>
      <section className="panel timeline-panel"><div className="panel-heading timeline-heading"><div><p className="eyebrow">SAVED PROGRESS</p><h2>Activity timeline <span className="count-badge">{events.length}</span></h2></div><span className={`connection-label ${busy ? 'active' : ''}`}><i />{connection}</span></div>
        {events.length ? <ol className="timeline">{events.map((item) => <li key={item.sequence}><span className={`timeline-icon ${item.type.endsWith('failed') ? 'failed' : ''}`}>{item.type.endsWith('completed') ? '✓' : item.type.endsWith('failed') ? '!' : '•'}</span><div className="timeline-content"><div className="event-title">{item.type.replaceAll('.', ' ')}</div><div className="event-detail">{item.details?.response || item.details?.error_type || (item.type === 'run.started' ? 'Worker started processing' : 'Run progress saved')}</div></div><time>{new Date(item.created_at).toLocaleTimeString()}</time><code className="sequence">#{item.sequence}</code></li>)}</ol> : <div className="timeline-empty"><span className="empty-icon">◷</span><div><strong>No progress events yet</strong><p>Start a run to see saved and live updates.</p></div></div>}
      </section>
      {runId && <p className="run-id-note">Tracking run <code>{runId}</code></p>}
      <footer>Progress is read from PostgreSQL and streamed by FastAPI over SSE.<span>Customer support learning project</span></footer>
    </main>
  );
}

createRoot(document.getElementById('root')).render(<App />);
