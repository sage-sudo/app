// Fetch Data button
document.getElementById('fetchData').addEventListener('click', async () => {
    const symbols = document.getElementById('symbols').value;
    const start_date = document.getElementById('start_date').value;
    const end_date = document.getElementById('end_date').value;
    const interval = document.getElementById('interval').value;

    const url = `/historical-data?symbols=${symbols}&start_date=${start_date}&end_date=${end_date}&interval=${interval}`;

    const response = await fetch(url);
    const data = await response.json();

    const tbody = document.querySelector('#dataTable tbody');
    tbody.innerHTML = '';

    for (const symbol in data) {
        if (Array.isArray(data[symbol])) {
            data[symbol].forEach(row => {
                const tr = document.createElement('tr');
                tr.innerHTML = `<td>${symbol}</td><td>${row.Date || row.Datetime || ''}</td><td>${row.Open || ''}</td><td>${row.Close || ''}</td><td>${row.High || ''}</td><td>${row.Low || ''}</td><td>${row.Volume || ''}</td>`;
                tbody.appendChild(tr);
            });
        }
    }
});

// Download CSV button
document.getElementById('downloadCsv').addEventListener('click', () => {
    const symbols = document.getElementById('symbols').value;
    const start_date = document.getElementById('start_date').value;
    const end_date = document.getElementById('end_date').value;
    const interval = document.getElementById('interval').value;

    const url = `/download-csv?symbols=${symbols}&start_date=${start_date}&end_date=${end_date}&interval=${interval}`;
    window.location.href = url;
});

// Plot Candlestick button
document.getElementById('plotChart').addEventListener('click', () => {
    const symbols = document.getElementById('symbols').value;

    if (!symbols) {
        alert('Please enter at least one symbol.');
        return;
    }

    const start_date = document.getElementById('start_date').value;
    const end_date = document.getElementById('end_date').value;
    const interval = document.getElementById('interval').value;

    // Take only the first symbol for plotting
    const firstSymbol = symbols.split(',')[0].trim();
    
    // Build URL with optional date params
    let url = `/plot-candlestick?symbols=${encodeURIComponent(firstSymbol)}&interval=${interval}`;
    if (start_date) url += `&start_date=${start_date}`;
    if (end_date) url += `&end_date=${end_date}`;
    
    window.open(url, '_blank');
});
