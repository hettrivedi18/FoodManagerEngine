// Shows a shop's live deals on its own website:
//   <script src="https://.../static/js/deals-embed.js" data-shop="pizzo" async></script>
// Everything from the feed is added as text, never as HTML. With no deals it shows nothing.
(() => {
  const script = document.currentScript;
  const feed = new URL(`/r/${encodeURIComponent(script.dataset.shop)}/deals.json`, script.src);

  function add(parent, name, text, style) {
    const node = document.createElement(name);
    if (text) node.textContent = text;
    node.style.cssText = style || '';
    return parent.appendChild(node);
  }

  function show({ deals }) {
    if (!deals.length) return;
    const box = document.createElement('section');
    box.setAttribute('aria-label', 'Deals');
    for (const deal of deals) {
      const card = add(box, 'div', '', 'border:1px solid #F6DFA8;background:#FFF4DC;color:#1F2A24;border-radius:14px;padding:14px 18px;margin:0 0 12px');
      add(card, 'strong', deal.title, 'display:block;font-size:1.2em');
      const days = deal.days.length === 7 ? 'Every day' : deal.days.join(', ');
      const [year, month, day] = deal.ends_on.split('-').map(Number);
      const ends = new Date(year, month - 1, day).toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
      add(card, 'span', deal.pies.map(pie => `${pie.quantity} × ${pie.name}`).join(' + ') + ` · $${deal.price}`, 'display:block');
      add(card, 'small', `${days}, through ${ends}`);
    }
    script.after(box);
  }

  fetch(feed).then(reply => reply.ok ? reply.json() : { deals: [] }).then(show).catch(() => {});
})();
