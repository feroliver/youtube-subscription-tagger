// Videos de favoritos y de News: agrupar/ordenar y, en favoritos, marcar como visto.
(function () {
    const dataNode = document.getElementById('favorites-videos-data');
    if (!dataNode) return;

    let videos = [];
    try {
        videos = JSON.parse(dataNode.textContent || '[]');
    } catch (error) {
        console.error('No se pudo leer la lista de videos', error);
    }

    const isFavorites = dataNode.dataset.mode === 'favorites';
    const placeholderSrc = dataNode.dataset.placeholder || '';
    const buttons = Array.from(document.querySelectorAll('.favorites-view-button'));
    const results = document.getElementById('favorites-results');
    const summary = document.getElementById('videos-summary');
    const showSeenToggle = document.getElementById('show-seen-toggle');
    const markAllButton = document.getElementById('mark-all-seen-button');
    const navBadge = document.getElementById('favorites-unseen-count');
    const updateStatus = document.getElementById('update-status');

    // Marcas de visto hechas mientras se buscan videos nuevos: tienen prioridad sobre la respuesta
    let pendingSeen = null;

    let viewMode = 'channel';

    const parseDate = (video) => new Date(video.published_at || 0);

    function escapeHtml(text) {
        return String(text ?? '')
            .replaceAll('&', '&amp;')
            .replaceAll('<', '&lt;')
            .replaceAll('>', '&gt;')
            .replaceAll('"', '&quot;')
            .replaceAll("'", '&#39;');
    }

    // "hace 3 h · jue 27/11 10:30"
    function formatDate(iso) {
        const date = new Date(iso);
        if (Number.isNaN(date.getTime())) return '';
        const minutes = Math.round((Date.now() - date.getTime()) / 60000);
        let ago;
        if (minutes < 60) ago = `hace ${Math.max(minutes, 1)} min`;
        else if (minutes < 48 * 60) ago = `hace ${Math.round(minutes / 60)} h`;
        else ago = `hace ${Math.round(minutes / 1440)} días`;
        const absolute = date.toLocaleString('es-AR', {
            weekday: 'short', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'
        });
        return `${ago} · ${absolute}`;
    }

    function visibleVideos() {
        return isFavorites && !showSeenToggle?.checked ? videos.filter(video => !video.seen) : videos;
    }

    function buildSections(list) {
        const byNewest = (a, b) => parseDate(b) - parseDate(a);
        if (viewMode === 'date_desc') return [{ title: null, videos: [...list].sort(byNewest) }];
        if (viewMode === 'date_asc') return [{ title: null, videos: [...list].sort((a, b) => parseDate(a) - parseDate(b)) }];
        if (viewMode === 'last_7_days') {
            const threshold = Date.now() - 7 * 86400000;
            return [{ title: null, videos: list.filter(video => parseDate(video).getTime() >= threshold).sort(byNewest) }];
        }
        const groups = new Map();
        list.forEach(video => {
            const channel = video.channel_title || 'Sin canal';
            if (!groups.has(channel)) groups.set(channel, []);
            groups.get(channel).push(video);
        });
        return Array.from(groups.entries())
            .sort((a, b) => a[0].localeCompare(b[0], 'es', { sensitivity: 'base' }))
            .map(([title, items]) => ({ title, videos: items.sort(byNewest) }));
    }

    function renderVideo(video, showChannel) {
        const seenButton = isFavorites
            ? `<button type="button" class="btn btn-small seen-toggle" data-video-id="${escapeHtml(video.video_id)}">${video.seen ? 'Marcar sin ver' : '✓ Visto'}</button>`
            : '';
        return `
            <li class="favorites-video-item${video.seen ? ' is-seen' : ''}" data-video-id="${escapeHtml(video.video_id)}">
                <a href="${escapeHtml(video.video_url)}" target="_blank" rel="noopener noreferrer" class="video-open" tabindex="-1" aria-hidden="true">
                    <img src="${escapeHtml(video.thumbnail_url || placeholderSrc)}" alt="" class="favorites-thumbnail" loading="lazy">
                </a>
                <div class="favorites-video-meta">
                    <a href="${escapeHtml(video.video_url)}" target="_blank" rel="noopener noreferrer" class="video-open">${escapeHtml(video.title)}</a>
                    <p>
                        ${showChannel ? `<strong>${escapeHtml(video.channel_title)}</strong> · ` : ''}
                        ${escapeHtml(formatDate(video.published_at))}
                        ${video.duration_text ? ` · ${escapeHtml(video.duration_text)}` : ''}
                    </p>
                </div>
                ${seenButton}
            </li>`;
    }

    function updateSummary() {
        const unseen = videos.filter(video => !video.seen).length;
        const channels = new Set(videos.map(video => video.channel_id)).size;
        if (summary) {
            summary.textContent = isFavorites
                ? `${unseen} sin ver de ${videos.length} videos, en ${channels} canales.`
                : `${videos.length} videos en ${channels} canales.`;
        }
        if (showSeenToggle) {
            showSeenToggle.parentElement.lastChild.textContent = ` Mostrar vistos (${videos.length - unseen})`;
        }
        if (markAllButton) markAllButton.disabled = unseen === 0;
        if (navBadge) {
            navBadge.textContent = String(unseen);
            navBadge.hidden = unseen === 0;
        }
    }

    function render() {
        updateSummary();
        const sections = buildSections(visibleVideos()).filter(section => section.videos.length);
        if (!sections.length) {
            const allSeen = isFavorites && videos.length && !showSeenToggle?.checked;
            const message = allSeen
                ? 'Ya viste todos los videos nuevos. 🎉'
                : (results.dataset.emptyMessage || 'No hay videos para mostrar.');
            results.innerHTML = `<p class="empty-state">${escapeHtml(message)}</p>`;
            return;
        }
        results.innerHTML = sections.map(section => `
            <section class="favorites-channel-group">
                ${section.title ? `<h2>${escapeHtml(section.title)} <span>(${section.videos.length})</span></h2>` : ''}
                <ul class="favorites-video-list">
                    ${section.videos.map(video => renderVideo(video, !section.title)).join('')}
                </ul>
            </section>
        `).join('');
    }

    async function setSeen(ids, seen) {
        const wanted = new Set(ids);
        if (pendingSeen) ids.forEach(id => pendingSeen.set(id, seen));
        videos.forEach(video => { if (wanted.has(video.video_id)) video.seen = seen; });
        render();
        try {
            const response = await fetch('/api/videos/visto', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ video_ids: ids, seen }),
                keepalive: true  // que se guarde aunque se esté abriendo otra pestaña
            });
            if (!response.ok) throw new Error(`Error ${response.status}`);
        } catch (error) {
            console.error('No se pudo guardar la marca de visto', error);
        }
    }

    buttons.forEach(button => {
        button.addEventListener('click', () => {
            buttons.forEach(other => other.classList.toggle('active', other === button));
            viewMode = button.dataset.view;
            render();
        });
    });

    if (isFavorites) {
        results.addEventListener('click', (event) => {
            const toggle = event.target.closest('.seen-toggle');
            if (toggle) {
                const video = videos.find(v => v.video_id === toggle.dataset.videoId);
                if (video) setSeen([video.video_id], !video.seen);
                return;
            }
            // Abrir un video lo marca como visto (con un instante de espera para que se abra el link)
            const link = event.target.closest('.video-open');
            if (link) {
                const item = link.closest('.favorites-video-item');
                const video = videos.find(v => v.video_id === item?.dataset.videoId);
                if (video && !video.seen) setTimeout(() => setSeen([video.video_id], true), 300);
            }
        });

        showSeenToggle?.addEventListener('change', render);

        markAllButton?.addEventListener('click', async () => {
            videos.forEach(video => { video.seen = true; if (pendingSeen) pendingSeen.set(video.video_id, true); });
            render();
            try {
                await fetch('/api/videos/visto-todos', { method: 'POST' });
            } catch (error) {
                console.error('No se pudieron marcar todos como vistos', error);
            }
        });
    }

    function setUpdateStatus(text, kind) {
        if (!updateStatus) return;
        updateStatus.textContent = text || '';
        updateStatus.className = `update-status ${kind || ''}`;
        updateStatus.hidden = !text;
    }

    // Busca videos nuevos en YouTube sin frenar la página: primero se ve lo guardado
    async function fetchNewVideos() {
        pendingSeen = new Map();
        setUpdateStatus('Buscando videos nuevos en YouTube…', 'is-loading');
        try {
            const response = await fetch('/api/favoritos/actualizar', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: '{}'
            });
            const result = await response.json();
            const before = new Set(videos.map(video => video.video_id));
            videos = (result.videos || []).map(video => (
                pendingSeen.has(video.video_id) ? { ...video, seen: pendingSeen.get(video.video_id) } : video
            ));
            const added = videos.filter(video => !before.has(video.video_id)).length;
            render();
            if (!result.success) {
                setUpdateStatus(result.message || 'No se pudo consultar YouTube. Se muestran los videos guardados.', 'is-error');
            } else if (added) {
                setUpdateStatus(`${added} video${added === 1 ? '' : 's'} nuevo${added === 1 ? '' : 's'}.`, 'is-success');
                setTimeout(() => setUpdateStatus(''), 5000);
            } else {
                setUpdateStatus('');
            }
        } catch (error) {
            console.error('No se pudieron buscar videos nuevos', error);
            setUpdateStatus('No se pudo consultar YouTube. Se muestran los videos guardados.', 'is-error');
        } finally {
            pendingSeen = null;
        }
    }

    render();
    if (isFavorites) fetchNewVideos();
})();
