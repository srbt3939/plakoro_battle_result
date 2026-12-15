function renderPlayerList(players) {
    const container = document.getElementById("player-list");
    // Sort names in browser via localeCompare("ja") per Q6
    const sorted = [...players].sort((a, b) => a.name.localeCompare(b.name, "ja"));

    container.innerHTML = sorted.length
        ? sorted.map(player => {
            const topPokemon = player.top_pokemon;
            const imageId = topPokemon ? getEmojiImageId(topPokemon.pokemon_id) : null;
            const avatar = imageId
                ? `<img src="../assets/images/emoji_images/${imageId}.webp" alt="${escapeHTML(topPokemon.name)}" loading="lazy">`
                : "🧑";
            return `
                <a class="player-card" href="player.html?id=${encodeURIComponent(player.id)}">
                    <span class="player-card-avatar">${avatar}</span>
                    <span class="player-card-name">${escapeHTML(player.name)}</span>
                </a>
            `;
        }).join("")
        : "<p>登録されているプレイヤーがいません。</p>";
}

async function main() {
    const container = document.getElementById("player-list");
    try {
        const [, , data] = await Promise.all([
            loadEmojiData("../"),
            initMemberBar("../"),
            apiFetch("/api/players?scope=season_4"),
        ]);
        renderPlayerList(data.players);
    } catch (error) {
        renderApiError(container, error, () => main());
    }
}

main();
