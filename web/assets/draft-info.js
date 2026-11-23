async function loadDraftInfo() {
  const roleLists = [...document.querySelectorAll('[data-role]')];
  const otherRoles = document.getElementById('otherRoles');
  try {
    const response = await fetch('/api/meta');
    if (!response.ok) throw new Error('Draft metadata unavailable');
    const {brawlers, pick_policy: evidence, rating_rules: rules} = await response.json();
    const byName = (a, b) => a.label.localeCompare(b.label);
    const names = rows => rows.sort(byName).map(brawler => brawler.label).join(', ') || 'None';
    document.getElementById('minGames').textContent = evidence.min_games.toLocaleString();
    document.getElementById('minPickRate').textContent =
      evidence.min_pick_rate.toLocaleString(undefined, {style:'percent', maximumFractionDigits:2});
    for (const item of document.querySelectorAll('[data-rule]')) {
      item.textContent = rules[item.dataset.rule].toLocaleString();
    }
    for (const item of document.querySelectorAll('[data-aggro]')) {
      item.textContent = '+' + rules.aggro_bonus[item.dataset.aggro];
    }
    for (const list of roleLists) {
      list.textContent = names(brawlers.filter(brawler => brawler.tags.includes(list.dataset.role)));
    }

    const mainTags = new Set(roleLists.map(list => list.dataset.role));
    const classes = {
      Support:'Supports', 'Damage Dealer':'Damage Dealers', Marksman:'Marksmen', Artillery:'Artillery',
      Assassin:'Assassins', Controller:'Controllers', Tank:'Tanks', '?':'Other brawlers',
    };
    const groups = new Map();
    for (const brawler of brawlers) {
      const showClass = brawler.class === 'Support' || brawler.class === 'Artillery' ||
        (brawler.class === 'Assassin' && brawler.tags.includes('assassin/dive'));
      if (!showClass && brawler.tags.some(tag => mainTags.has(tag))) continue;
      const group = classes[brawler.class] || brawler.class;
      if (!groups.has(group)) groups.set(group, []);
      groups.get(group).push(brawler);
    }
    otherRoles.replaceChildren(...[...groups.keys()].sort().map(group => {
      const details = document.createElement('details');
      const heading = document.createElement('summary');
      const list = document.createElement('p');
      heading.textContent = group;
      list.textContent = names(groups.get(group));
      details.append(heading, list);
      return details;
    }));
  } catch {
    for (const list of [...roleLists, otherRoles]) list.textContent = 'Brawler list unavailable.';
  }
}

loadDraftInfo();
