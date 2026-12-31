#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""IL QUIZZONE MATTO - di FrancescoB e Rinox
Quiz a squadre con qualificazione, spareggio e finale: il Mac fa lo schermo, i telefoni fanno da pulsantiera.
Avvio:   python3 quiz.py        Chiusura: Ctrl + C
Al primo avvio sul Mac crea anche l'app "Quizzone Matto": da li' in poi basta un doppio clic.
In automatico la serata va avanti da sola, con la voce che legge le domande. Non serve installare altro. Sul Mac i telefoni devono stare sullo stesso Wi-Fi.

  /            telefoni delle squadre
  /tabellone   schermo grande
  /regia       telecomando del presentatore, con la risposta giusta (chiede il PIN o la password)

ONLINE (per esempio su Render): si attiva da solo se esiste la variabile QUIZ_PASSWORD
(va bene anche TOMBOLA_PASSWORD). Start command: python3 quiz.py
"""
import hashlib, hmac, json, os, random, re, secrets, signal, socket, subprocess, sys, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

FILE = os.environ.get("QUIZ_FILE") or os.path.join(os.path.expanduser("~"), ".quizzone-matto.json")
RND = random.SystemRandom()
PASSWORD = os.environ.get("QUIZ_PASSWORD") or os.environ.get("TOMBOLA_PASSWORD") or ""
WEB = bool(PASSWORD or os.environ.get("RENDER"))      # True = online, False = sul Mac
if WEB and len(PASSWORD) < 8:
    sys.exit("Imposta QUIZ_PASSWORD con almeno 8 caratteri.")
PIN = PASSWORD if WEB else "%06d" % RND.randrange(10 ** 6)   # apre la regia da un altro dispositivo
KEY = (hashlib.pbkdf2_hmac("sha256", PASSWORD.encode(), b"quizzone-matto", 200000).hex() if WEB
       else secrets.token_hex(24))       # chiave dei comandi
FAILS = []                               # tentativi di accesso sbagliati, per frenarli
CV = threading.Condition(threading.RLock())
VERSION = 0
ONLINE = {}                              # id squadra -> collegamenti aperti
PORT = 8080
MAX_TEAMS, MAX_MINE, MAX_LINE = 150, 1500, 140

# ---------- regole ----------
TYPES = {
    "normale": ("Domanda", "Cinque risposte, una sola giusta."),
    "colpo": ("Colpo d’occhio", "Un’immagine appare per pochi secondi. Contate in fretta!"),
    "memoria": ("Memoria fotografica", "Guardate le figure e i colori: poi spariscono."),
    "mirror": ("Allo specchio", "Leggete la parola capovolta allo specchio."),
    "groviglio": ("Il groviglio", "Seguite i fili: uno solo arriva alla stella."),
    "fortuna": ("La fortuna", "Qui non serve sapere: si tira a indovinare."),
}
PAZZE = ["memoria", "groviglio", "colpo", "mirror", "fortuna"]
PARTI = [
    ("Domande di prova", "Servono a provare le pulsantiere: i punti non contano."),
    ("Qualificazione", "Risposta giusta: più siete veloci, più punti prendete. Sbagliata: ne perdete. Se non rispondete, zero."),
    ("Spareggio", "Sfida lampo per chi è rimasto fuori. Si riparte da zero: le prime due vanno in finale."),
    ("Finale", "Si riparte da zero. Chi vince qui vince la serata."),
]
# difficolta' 1 facile, 2 media, 3 difficile; 0 = domanda pazza
PUNTI = {1: 1000, 2: 900, 3: 800, 0: 1200}      # massimo per domanda
SECONDI = {1: 8, 2: 10, 3: 12, 0: 12}           # tempo per rispondere
RESTA = .3                                       # quota di punti che resta all'ultimo secondo
ERRORE = .5                                      # chi sbaglia perde questa parte
EQUO = .2                                        # equo compenso massimo

BANK = json.loads(r'''[["Storia", "In che anno è caduto il Muro di Berlino?", ["1989", "1991", "1987", "1985", "1993"], 1],
["Storia", "Chi fu il primo imperatore romano?", ["Augusto", "Giulio Cesare", "Nerone", "Traiano", "Costantino"], 2],
["Storia", "Quale nave affondò nel 1912 dopo aver urtato un iceberg?", ["Titanic", "Lusitania", "Andrea Doria", "Britannic", "Costa Concordia"], 1],
["Storia", "In quale isola morì Napoleone?", ["Sant’Elena", "Elba", "Corsica", "Malta", "Capri"], 2],
["Storia", "Chi guidò la spedizione dei Mille?", ["Giuseppe Garibaldi", "Camillo Benso di Cavour", "Giuseppe Mazzini", "Nino Bixio", "Francesco Crispi"], 1],
["Storia", "Chi fu il primo uomo a camminare sulla Luna?", ["Neil Armstrong", "Buzz Aldrin", "Jurij Gagarin", "Michael Collins", "Pete Conrad"], 2],
["Storia", "Quale faraone è famoso per la tomba trovata quasi intatta nel 1922?", ["Tutankhamon", "Ramses II", "Cheope", "Akhenaton", "Ramses III"], 1],
["Storia", "Quale città fu la prima capitale del Regno d’Italia?", ["Torino", "Firenze", "Roma", "Milano", "Napoli"], 2],
["Storia", "Chi era il re d’Italia nel 1861?", ["Vittorio Emanuele II", "Umberto I", "Carlo Alberto", "Vittorio Emanuele III", "Vittorio Amedeo II"], 2],
["Storia", "Quale generale cartaginese attraversò le Alpi con gli elefanti?", ["Annibale", "Asdrubale", "Amilcare", "Scipione", "Pirro"], 1],
["Storia", "Giulio Cesare fu ucciso alle Idi di marzo: che giorno era?", ["15", "1", "10", "20", "25"], 2],
["Geografia", "Qual è la capitale dell’Australia?", ["Canberra", "Sydney", "Melbourne", "Perth", "Brisbane"], 2],
["Geografia", "Qual è il lago più grande d’Italia?", ["Lago di Garda", "Lago Maggiore", "Lago di Como", "Lago Trasimeno", "Lago di Bolsena"], 1],
["Geografia", "Qual è la capitale del Canada?", ["Ottawa", "Toronto", "Montréal", "Vancouver", "Calgary"], 2],
["Geografia", "Quale fiume attraversa Parigi?", ["Senna", "Loira", "Rodano", "Reno", "Danubio"], 1],
["Geografia", "Qual è lo Stato più piccolo del mondo?", ["Città del Vaticano", "Monaco", "San Marino", "Liechtenstein", "Malta"], 1],
["Geografia", "In quale oceano si trova il Madagascar?", ["Indiano", "Atlantico", "Pacifico", "Artico", "Antartico"], 2],
["Geografia", "Qual è la regione italiana più estesa?", ["Sicilia", "Piemonte", "Sardegna", "Lombardia", "Toscana"], 1],
["Geografia", "Qual è la capitale della Turchia?", ["Ankara", "Istanbul", "Smirne", "Antalya", "Bursa"], 2],
["Geografia", "Qual è il fiume più lungo d’Italia?", ["Po", "Adige", "Tevere", "Arno", "Ticino"], 1],
["Geografia", "In quale Stato si trova Machu Picchu?", ["Perù", "Bolivia", "Messico", "Cile", "Ecuador"], 1],
["Geografia", "Qual è il capoluogo della Basilicata?", ["Potenza", "Matera", "Campobasso", "Catanzaro", "Crotone"], 2],
["Cinema e TV", "Chi ha diretto «La vita è bella»?", ["Roberto Benigni", "Massimo Troisi", "Giuseppe Tornatore", "Nanni Moretti", "Gabriele Salvatores"], 1],
["Cinema e TV", "In quale città vive la famiglia Simpson?", ["Springfield", "South Park", "Quahog", "Riverdale", "Hill Valley"], 1],
["Cinema e TV", "Quale attore interpreta Jack in «Titanic»?", ["Leonardo DiCaprio", "Brad Pitt", "Johnny Depp", "Matt Damon", "Tom Cruise"], 1],
["Cinema e TV", "Come si chiama il ragioniere interpretato da Paolo Villaggio?", ["Fantozzi", "Filini", "Fracchia", "Calboni", "Fantoni"], 1],
["Cinema e TV", "Chi ha diretto «Pulp Fiction»?", ["Quentin Tarantino", "Martin Scorsese", "Steven Spielberg", "Oliver Stone", "Robert Altman"], 1],
["Cinema e TV", "Qual è il primo film da regista di Massimo Troisi, del 1981?", ["Ricomincio da tre", "Scusate il ritardo", "Le vie del Signore sono finite", "Non ci resta che piangere", "Pensavo fosse amore… invece era un calesse"], 2],
["Cinema e TV", "Di che colore è la pillola che Neo prende in «Matrix»?", ["Rossa", "Blu", "Verde", "Gialla", "Bianca"], 1],
["Cinema e TV", "Quale commissario vive a Vigata?", ["Montalbano", "Ricciardi", "Rocco Schiavone", "Maigret", "Coliandro"], 1],
["Cinema e TV", "Chi interpreta il Gladiatore nel film del 2000?", ["Russell Crowe", "Mel Gibson", "Gerard Butler", "Joaquin Phoenix", "Hugh Jackman"], 2],
["Cinema e TV", "Come si chiama il leoncino protagonista de «Il re leone»?", ["Simba", "Mufasa", "Scar", "Nala", "Timon"], 1],
["Cinema e TV", "Con quale film Paolo Sorrentino ha vinto l’Oscar?", ["La grande bellezza", "Il divo", "Youth", "È stata la mano di Dio", "Loro"], 2],
["Musica", "Chi portò al successo «Azzurro» nel 1968?", ["Adriano Celentano", "Gianni Morandi", "Little Tony", "Bobby Solo", "Rita Pavone"], 1],
["Musica", "Chi era il cantante dei Queen?", ["Freddie Mercury", "David Bowie", "Mick Jagger", "Robert Plant", "Roger Daltrey"], 1],
["Musica", "Quante corde ha un violino?", ["4", "5", "6", "3", "8"], 2],
["Musica", "Da quale città venivano i Beatles?", ["Liverpool", "Londra", "Manchester", "Birmingham", "Leeds"], 2],
["Musica", "Chi canta «Albachiara»?", ["Vasco Rossi", "Ligabue", "Zucchero", "Antonello Venditti", "Piero Pelù"], 1],
["Musica", "Chi ha composto «La Traviata»?", ["Giuseppe Verdi", "Giacomo Puccini", "Gioachino Rossini", "Gaetano Donizetti", "Vincenzo Bellini"], 2],
["Musica", "Quale cantautore napoletano ha scritto «Napule è»?", ["Pino Daniele", "Edoardo Bennato", "Nino D’Angelo", "Massimo Ranieri", "Gigi D’Alessio"], 1],
["Musica", "Quale gruppo ha vinto l’Eurovision 2021 con «Zitti e buoni»?", ["Måneskin", "Pinguini Tattici Nucleari", "Lo Stato Sociale", "Negramaro", "Negrita"], 1],
["Musica", "Chi ha scritto con Migliacci e cantato «Nel blu dipinto di blu»?", ["Domenico Modugno", "Claudio Villa", "Renato Carosone", "Fred Buscaglione", "Gino Paoli"], 1],
["Musica", "Chi è chiamato il Re del Pop?", ["Michael Jackson", "Elvis Presley", "Prince", "Stevie Wonder", "Lionel Richie"], 1],
["Musica", "Chi canta «La canzone del sole»?", ["Lucio Battisti", "Lucio Dalla", "Francesco De Gregori", "Rino Gaetano", "Ivan Graziani"], 2],
["Sport", "Quale nazionale ha vinto i Mondiali di calcio 2006?", ["Italia", "Francia", "Germania", "Brasile", "Argentina"], 1],
["Sport", "Quanti giocatori per squadra ci sono in campo nella pallavolo?", ["6", "5", "7", "8", "11"], 1],
["Sport", "Chi segnò la «mano de Dios» nel 1986?", ["Diego Armando Maradona", "Pelé", "Gabriel Batistuta", "Mario Kempes", "Zico"], 1],
["Sport", "Di che colore è la maglia del primo in classifica al Giro d’Italia?", ["Rosa", "Gialla", "Verde", "Rossa", "Azzurra"], 1],
["Sport", "Quanto vale una meta nel rugby a 15?", ["5 punti", "3 punti", "6 punti", "7 punti", "4 punti"], 2],
["Sport", "In quale città si trova lo stadio San Siro?", ["Milano", "Torino", "Roma", "Genova", "Napoli"], 1],
["Sport", "Quale pilota è soprannominato «Il Dottore»?", ["Valentino Rossi", "Max Biaggi", "Loris Capirossi", "Marco Simoncelli", "Marco Melandri"], 1],
["Sport", "Su quale superficie si gioca Wimbledon?", ["Erba", "Terra rossa", "Cemento", "Sintetico", "Parquet"], 1],
["Sport", "Chi ha vinto l’oro olimpico dei 100 metri a Tokyo 2020?", ["Marcell Jacobs", "Usain Bolt", "Fred Kerley", "Filippo Tortu", "André De Grasse"], 2],
["Sport", "Con quante palline, bianca compresa, si gioca a palla 8?", ["16", "15", "10", "22", "9"], 3],
["Sport", "Quale scuderia di Formula 1 ha sede a Maranello?", ["Ferrari", "McLaren", "Williams", "Sauber", "Red Bull"], 1],
["Scienza", "Qual è il pianeta più grande del Sistema solare?", ["Giove", "Saturno", "Nettuno", "Terra", "Urano"], 1],
["Scienza", "Qual è il simbolo chimico dell’oro?", ["Au", "Ag", "Or", "Fe", "O"], 1],
["Scienza", "Quante zampe ha un ragno?", ["8", "6", "10", "12", "4"], 1],
["Scienza", "Quale gas assorbono le piante per la fotosintesi?", ["Anidride carbonica", "Ossigeno", "Azoto", "Elio", "Idrogeno"], 1],
["Scienza", "Quale organo produce l’insulina?", ["Pancreas", "Fegato", "Milza", "Reni", "Stomaco"], 2],
["Scienza", "Quanti denti ha di solito un adulto, denti del giudizio compresi?", ["32", "28", "30", "36", "24"], 2],
["Scienza", "Quale pianeta è chiamato «pianeta rosso»?", ["Marte", "Venere", "Mercurio", "Giove", "Urano"], 1],
["Scienza", "Qual è l’animale terrestre più veloce?", ["Ghepardo", "Leone", "Antilope", "Levriero", "Gazzella"], 1],
["Scienza", "Chi formulò la teoria della relatività?", ["Albert Einstein", "Isaac Newton", "Galileo Galilei", "Niels Bohr", "Stephen Hawking"], 1],
["Scienza", "Qual è il numero primo pari?", ["2", "4", "6", "0", "Nessuno"], 1],
["Scienza", "Qual è l’osso più lungo del corpo umano?", ["Femore", "Tibia", "Omero", "Perone", "Radio"], 1],
["Cucina", "Qual è l’ingrediente principale dell’hummus?", ["Ceci", "Lenticchie", "Fagioli", "Fave", "Piselli"], 1],
["Cucina", "Con quale frutto si fa il guacamole?", ["Avocado", "Lime", "Mango", "Cetriolo", "Papaya"], 1],
["Cucina", "Quale formaggio va nella carbonara tradizionale?", ["Pecorino romano", "Mozzarella", "Gorgonzola", "Ricotta", "Taleggio"], 1],
["Cucina", "Di quale città è tipico il pesto di basilico?", ["Genova", "Napoli", "Palermo", "Bologna", "Torino"], 1],
["Cucina", "Quale liquore si mette di solito nel tiramisù?", ["Marsala", "Limoncello", "Grappa", "Sambuca", "Amaretto"], 2],
["Cucina", "Che cosa si aggiunge a prosecco e soda per fare lo Spritz?", ["Aperol o altro bitter", "Rum", "Vodka", "Tequila", "Whisky"], 1],
["Cucina", "Da quale pianta si ricava la tequila?", ["Agave", "Canna da zucchero", "Mais", "Orzo", "Vite"], 2],
["Cucina", "Di quale regione è tipica la ’nduja?", ["Calabria", "Puglia", "Sardegna", "Umbria", "Basilicata"], 2],
["Cucina", "Quale spezia dà il giallo al risotto alla milanese?", ["Zafferano", "Curcuma", "Curry", "Paprika", "Cannella"], 1],
["Cucina", "Quali tre ingredienti compongono il Negroni?", ["Gin, vermut rosso, bitter", "Vodka, lime, zucchero", "Rum, menta, soda", "Whisky, bitter, limone", "Gin, tonica, lime"], 2],
["Cucina", "Di quale isola è tipico il pane carasau?", ["Sardegna", "Sicilia", "Capri", "Elba", "Ischia"], 1],
["Arte e libri", "Chi ha dipinto la «Gioconda»?", ["Leonardo da Vinci", "Michelangelo", "Raffaello", "Botticelli", "Caravaggio"], 1],
["Arte e libri", "Chi ha scritto «I promessi sposi»?", ["Alessandro Manzoni", "Giovanni Verga", "Ugo Foscolo", "Giacomo Leopardi", "Italo Svevo"], 1],
["Arte e libri", "Chi accompagna Dante nell’Inferno?", ["Virgilio", "Beatrice", "Omero", "San Bernardo", "Caronte"], 2],
["Arte e libri", "Chi ha scolpito il «David» custodito alla Galleria dell’Accademia di Firenze?", ["Michelangelo", "Donatello", "Bernini", "Canova", "Cellini"], 1],
["Arte e libri", "Quale pittore si tagliò un orecchio?", ["Vincent van Gogh", "Claude Monet", "Paul Gauguin", "Pablo Picasso", "Paul Cézanne"], 1],
["Arte e libri", "Chi ha creato Sherlock Holmes?", ["Arthur Conan Doyle", "Agatha Christie", "Edgar Allan Poe", "Georges Simenon", "Maurice Leblanc"], 2],
["Arte e libri", "Chi ha dipinto «Guernica»?", ["Pablo Picasso", "Salvador Dalí", "Joan Miró", "Francisco Goya", "Diego Velázquez"], 2],
["Arte e libri", "Chi ha scritto «Pinocchio»?", ["Carlo Collodi", "Gianni Rodari", "Edmondo De Amicis", "Emilio Salgari", "Ippolito Nievo"], 1],
["Arte e libri", "In quale museo si trova la «Nascita di Venere»?", ["Uffizi", "Louvre", "Prado", "Brera", "Musei Vaticani"], 2],
["Arte e libri", "Chi ha scritto «1984»?", ["George Orwell", "Aldous Huxley", "Ray Bradbury", "Ernest Hemingway", "Isaac Asimov"], 1],
["Arte e libri", "Chi è l’autore di «Natale in casa Cupiello»?", ["Eduardo De Filippo", "Totò", "Luigi Pirandello", "Raffaele Viviani", "Eduardo Scarpetta"], 2],
["Campania", "Quale vulcano distrusse Pompei?", ["Vesuvio", "Etna", "Stromboli", "Vulcano", "Campi Flegrei"], 1],
["Campania", "Chi progettò la Reggia di Caserta?", ["Luigi Vanvitelli", "Filippo Brunelleschi", "Gian Lorenzo Bernini", "Andrea Palladio", "Francesco Borromini"], 2],
["Campania", "Qual era il nome greco di Paestum?", ["Poseidonia", "Partenope", "Elea", "Neapolis", "Metaponto"], 3],
["Campania", "Quale filosofo nacque a Elea, l’odierna Velia?", ["Parmenide", "Socrate", "Platone", "Epicuro", "Pitagora"], 3],
["Campania", "A chi deve il nome Capo Palinuro?", ["Al timoniere di Enea", "A un re normanno", "A un santo", "A una sirena", "A un console romano"], 2],
["Campania", "Quale scienziato americano studiò la dieta mediterranea nel Cilento?", ["Ancel Keys", "Linus Pauling", "Jonas Salk", "Robert Atkins", "Albert Sabin"], 3],
["Campania", "In quale isola si trova la Grotta Azzurra?", ["Capri", "Ischia", "Procida", "Ponza", "Ventotene"], 1],
["Campania", "A quale santo è dedicata la Certosa di Padula?", ["San Lorenzo", "San Martino", "San Gennaro", "San Matteo", "San Bruno"], 3],
["Campania", "Chi è il patrono di Salerno?", ["San Matteo", "San Gennaro", "Sant’Andrea", "San Nicola", "San Costabile"], 2],
["Campania", "Quale dolce a sfoglia o frolla è ripieno di ricotta e semolino?", ["Sfogliatella", "Babà", "Pastiera", "Struffoli", "Cannolo"], 1],
["Campania", "A quale regina è dedicata la pizza con pomodoro, mozzarella e basilico?", ["Margherita", "Elena", "Maria Carolina", "Giovanna", "Letizia"], 1],
["Curiosità", "Che cosa colleziona un filatelico?", ["Francobolli", "Monete", "Farfalle", "Etichette", "Conchiglie"], 2],
["Curiosità", "Quante carte ha un mazzo di napoletane?", ["40", "52", "36", "54", "50"], 1],
["Curiosità", "Quale animale è simbolo del WWF?", ["Panda", "Tigre", "Orso polare", "Aquila", "Elefante"], 1],
["Curiosità", "Di che colore è la scatola nera degli aerei?", ["Arancione", "Nera", "Gialla", "Grigia", "Bianca"], 2],
["Curiosità", "Che numero è ’O pazzo nella smorfia?", ["22", "23", "33", "90", "17"], 1],
["Curiosità", "Come si chiama la paura degli spazi chiusi?", ["Claustrofobia", "Agorafobia", "Aracnofobia", "Acrofobia", "Nictofobia"], 1],
["Curiosità", "Quante facce ha un dado da gioco classico?", ["6", "8", "4", "12", "10"], 1],
["Curiosità", "In quale gioco si dice «scacco matto»?", ["Scacchi", "Dama", "Backgammon", "Risiko", "Monopoli"], 1],
["Curiosità", "Quale segno zodiacale viene subito dopo il Leone?", ["Vergine", "Bilancia", "Cancro", "Scorpione", "Acquario"], 1],
["Curiosità", "Quanti anni si festeggiano con le nozze d’argento?", ["25", "50", "10", "40", "30"], 2],
["Storia", "In che anno Cristoforo Colombo arrivò in America?", 1492, 3, ""],
["Storia", "In che anno fu proclamato il Regno d’Italia?", 1861, 3, ""],
["Storia", "In che anno l’uomo mise piede sulla Luna per la prima volta?", 1969, 3, ""],
["Geografia", "Quanti metri è alto il Monte Bianco?", 4806, 3, "metri"],
["Geografia", "Quanti metri è alto l’Everest?", 8849, 3, "metri"],
["Geografia", "Quante sono le regioni italiane?", 20, 3, "regioni"],
["Scienza", "Quante ossa ha uno scheletro umano adulto?", 206, 3, "ossa"],
["Scienza", "Quanti giorni impiega Mercurio a girare intorno al Sole?", 88, 3, "giorni"],
["Sport", "Quanti metri è lunga una maratona?", 42195, 3, "metri"],
["Sport", "Qual è il record del mondo di salto in alto di Javier Sotomayor, in centimetri?", 245, 3, "centimetri"],
["Arte e libri", "Quanti canti ha la Divina Commedia?", 100, 3, "canti"],
["Arte e libri", "In che anno uscì la prima parte del «Don Chisciotte»?", 1605, 3, ""],
["Cinema e TV", "In che anno uscì al cinema «Titanic» di James Cameron?", 1997, 3, ""],
["Musica", "In che anno Domenico Modugno vinse Sanremo con «Nel blu dipinto di blu»?", 1958, 3, ""],
["Campania", "In che anno dopo Cristo il Vesuvio distrusse Pompei?", 79, 3, ""],
["Campania", "Quanti metri è alto il Vesuvio?", 1281, 3, "metri"],
["Curiosità", "Quante caselle ha una scacchiera?", 64, 3, "caselle"],
["Cinema e TV", "Come si chiama il pupazzo rosso di «Striscia la notizia»?", ["Gabibbo", "Uan", "Five", "Topo Gigio", "Dodò"], 1],
["Storia", "In quale mese del 1946 gli italiani votarono tra monarchia e repubblica?", ["Giugno", "Aprile", "Settembre", "Marzo", "Dicembre"], 2]]''')


def text(v, n):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(v if v is not None else "")).strip()[:n]


def as_int(v, lo, hi):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError, OverflowError):
        return lo


def number(v):
    """'1.861' o '1 861' -> 1861; None se non e' un numero intero."""
    s = re.sub(r"[\s.'’]", "", str(v if v is not None else ""))
    return int(s) if re.fullmatch(r"-?[0-9]{1,12}", s) else None


def qid(q):
    return hashlib.sha1((q["cat"] + "|" + q["q"]).lower().encode()).hexdigest()[:10]


def parse_line(line):
    """Una domanda per riga, campi separati da |  (oppure ; o tabulazione, incollando da Excel).
    Categoria | Domanda | giusta | fino a quattro sbagliate
    Categoria | Domanda | Vero            Categoria | Domanda | #1861 | anno"""
    sep = "|" if "|" in line else "\t" if "\t" in line else ";"
    f = [text(x, 220) for x in line.split(sep)]
    while f and not f[-1]:
        f.pop()
    if len(f) < 3 or not f[1]:
        raise ValueError("servono almeno categoria, domanda e risposta")
    q = {"cat": f[0][:30] or "Mie domande", "q": f[1], "d": 2}
    if f[2].startswith("#"):
        n = number(f[2][1:])
        if n is None:
            raise ValueError("dopo # ci vuole un numero intero")
        q.update(n=n, u=f[3][:20] if len(f) > 3 else "")
    elif f[2].lower() in ("vero", "falso") and (len(f) == 3 or [x.lower() for x in f[3:]] in (["vero"], ["falso"])):
        q.update(a=["Vero", "Falso"] if f[2].lower() == "vero" else ["Falso", "Vero"], vf=1)
    else:
        a = [x[:90] for x in f[2:7] if x]
        if len(a) < 2:
            raise ValueError("serve almeno una risposta sbagliata")
        if len({x.lower() for x in a}) < len(a):
            raise ValueError("ci sono due risposte uguali")
        q["a"] = a
    q["id"] = qid(q)
    return q


BUILTIN = {}
for _r in BANK:
    _q = {"cat": _r[0], "q": _r[1], "d": _r[3]}
    _q.update({"a": _r[2]} if isinstance(_r[2], list) else {"n": _r[2], "u": _r[4]})
    _q["id"] = qid(_q)
    BUILTIN[_q["id"]] = _q


# ---------- stato ----------
def blank():
    return {"v": 2, "phase": "lobby", "step": 0, "m": 0, "idx": -1, "line": [], "teams": {}, "ans": {}, "res": {},
            "left": 0, "end": 0, "at": 0, "pause": False, "used": [], "mine": [],
            "cfg": {"n": 45, "ns": 5, "nf": 10, "q": 10, "secs": 0, "every": 3, "phone": True, "eq": True, "auto": True, "voice": True, "wait": 0, "ssid": "", "wifi": "",
                    "off": [], "types": {t: True for t in PAZZE}, "source": "tutte"}}


def valid(s):
    if isinstance(s, dict) and s.get("v") == 2 and isinstance(s.get("cfg"), dict):    # partite salvate prima dell'automatico
        for a, b in ((s, blank()), (s["cfg"], blank()["cfg"])):
            for k in ("at", "pause", "auto", "voice", "wait"):
                if k in b:
                    a.setdefault(k, b[k])
    return isinstance(s, dict) and s.get("v") == 2 and set(blank()) <= set(s) and isinstance(s["cfg"], dict) and set(blank()["cfg"]) <= set(s["cfg"])


def wake(s):
    """Dopo un riavvio una domanda lasciata a meta' riparte dalla lettura."""
    if s["phase"] in ("flash", "open", "closed"):
        s.update(phase="read", ans={}, end=0)
    s["at"] = time.time() + 12 if s["cfg"]["auto"] and s["phase"] not in ("lobby", "end") else 0
    return s


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            s = json.load(f)
        if valid(s):
            return wake(s)
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return blank()


S = load()
FRESH = WEB and not S["teams"] and not S["mine"]   # appena avviato online: aspetta che il tabellone riporti la partita


def changed(save=True):
    global VERSION
    VERSION += 1
    if save:
        tmp = FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(S, f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, FILE)
        except OSError as e:
            print("Attenzione, partita non salvata:", e)
    CV.notify_all()


# ---------- domande pazze: disegnate al momento, sempre diverse ----------
COL = [("rosso", "#d8232f"), ("giallo", "#ffc82e"), ("verde", "#0e8a50"), ("blu", "#1f5fe0"), ("nero", "#0c1230")]
FIG = {"stella": "M0-46 13-14 47-14 20 7 30 40 0 20-30 40-20 7-47-14-13-14Z",
       "cuore": "M0 40C-60 0-40-44-14-40-4-38 0-28 0-24 0-28 4-38 14-40 40-44 60 0 0 40Z",
       "quadrato": "M-36-36H36V36H-36Z", "triangolo": "M0-42 44 36H-44Z",
       "cerchio": "M-40 0A40 40 0 1 0 40 0 40 40 0 1 0-40 0Z", "rombo": "M0-46 36 0 0 46-36 0Z"}
PAROLE = ["CASTELLO CARTELLO CANCELLO CAPPELLO CASTORO", "MARTELLO MANTELLO MASTELLO MONTELLO MARCELLO",
          "COLLINA CORTINA CANTINA CARTINA CASCINA", "FORMICA FORNAIO FORTUNA FORMULA FORNACE",
          "PALLONE PADRONE PATRONO PARLARE PAVONE", "SPERANZA SPAVENTO SPLENDORE SPIAGGIA SPAZZOLA"]
FONT = 'font-family="Futura,Avenir Next,sans-serif" font-weight="700" text-anchor="middle"'


def fig(f, c, x, y, k=1.0, r=0, extra=""):
    return '<path d="%s" fill="%s" %s transform="translate(%d %d) rotate(%d) scale(%s)"/>' % (FIG[f], c, extra, x, y, r, k)


def svg(s):
    return '<svg viewBox="0 0 900 540" role="img" aria-label="Immagine della domanda">%s</svg>' % s


def mix(a):
    return RND.sample(list(a), len(a))


def pazza(t):
    e = {"t": t, "id": "pazza-" + secrets.token_hex(5), "cat": "Domanda pazza", "d": 0}
    if t == "colpo":
        n, k, s = RND.randrange(7, 14), RND.randrange(5), ""
        for i, c in enumerate(RND.sample(range(40), 34)):
            x, y = 62 + c % 8 * 111 + RND.randrange(-13, 13), 62 + c // 8 * 104 + RND.randrange(-13, 13)
            f, col = (("stella", COL[1][1]) if i < n else ("stella", COL[2][1]) if i % 3 == 0 else
                      ("triangolo" if i % 3 == 1 else "cerchio", COL[3 if i % 2 else 0][1]))
            s += fig(f, col, x, y, .8, RND.randrange(70))
        e.update(q="Quante stelle gialle c’erano?", flash=4, img=svg(s), a=[str(n + i - k) for i in range(5)], r=k)
    elif t == "memoria":
        f, c, k = mix(FIG), [RND.randrange(5) for _ in range(6)], RND.randrange(6)
        s = "".join(fig(x, COL[c[i]][1], 170 + i % 3 * 280, 145 + i // 3 * 250, 2) for i, x in enumerate(f))
        fem = f[k] == "stella"
        nomi = ["rossa", "gialla", "verde", "blu", "nera"] if fem else [x[0] for x in COL]
        e.update(q="Di che colore era %s %s?" % ("la" if fem else "il", f[k]), flash=6, img=svg(s), a=[x.capitalize() for x in nomi], r=c[k])
    elif t == "mirror":
        a = mix(RND.choice(PAROLE).split())
        r = RND.randrange(5)
        s = ('<text x="450" y="300" %s font-size="128" fill="#0c1230" transform="rotate(180 450 270) translate(900 0) scale(-1 1)" '
             'textLength="800" lengthAdjust="spacingAndGlyphs">%s</text>' % (FONT, a[r]))
        e.update(q="Che parola è?", img=svg(s), a=a, r=r)
    elif t == "groviglio":
        X, Y, col, s = [90, 260, 430, 600, 790], [60, 165, 270, 375, 480], [list(range(5))] + [mix(range(5)) for _ in range(4)], ""
        fine = RND.randrange(5)
        for c in range(4):
            for l in mix(range(5)):
                a, b, y, z = X[c], X[c + 1], Y[col[c][l]], Y[col[c + 1][l]]
                d = "M%d %dC%d %d %d %d %d %d" % (a, y, (a + b) // 2, y, (a + b) // 2, z, b, z)
                s += ('<path d="%s" fill="none" stroke="#fff" stroke-width="24"/><path d="%s" fill="none" stroke="#1238a8" '
                      'stroke-width="10" stroke-linecap="round"/>' % (d, d))
        for i, y in enumerate(Y):
            s += '<circle cx="60" cy="%d" r="34" fill="#0c1230"/><text x="60" y="%d" %s font-size="40" fill="#fff">%s</text>' % (y, y + 14, FONT, "ABCDE"[i])
            s += (fig("stella", COL[1][1], 835, y, 1.05, 0, 'stroke="#0c1230" stroke-width="4"') if i == fine else
                  '<circle cx="825" cy="%d" r="16" fill="#8a93b8"/>' % y)
        e.update(q="Quale filo arriva alla stella?", img=svg(s), a=["Filo " + x for x in "ABCDE"], r=col[4].index(fine))
    else:
        s = "".join('<path d="M%d 400L%d 170H%dL%d 400Z" fill="#d8232f" stroke="#0c1230" stroke-width="6"/><text x="%d" y="325" %s '
                    'font-size="72" fill="#fff">%d</text>' % (35 + i * 170, 60 + i * 170, 130 + i * 170, 155 + i * 170, 95 + i * 170, FONT, i + 1)
                    for i in range(5))
        e.update(q="Sotto quale bicchiere è nascosta la pallina?", img=svg(s),
                 a=["Il primo", "Il secondo", "Il terzo", "Il quarto", "Il quinto"], r=RND.randrange(5))
    return e


# ---------- scaletta ----------
def bank():
    b = {} if S["cfg"]["source"] == "mie" else dict(BUILTIN)
    if S["cfg"]["source"] != "pronte":
        b.update({q["id"]: q for q in S["mine"]})
    return b


def every():
    b = dict(BUILTIN)
    b.update({q["id"]: q for q in S["mine"]})
    return b


def entry(q):
    """Voce della scaletta: copia della domanda con le risposte gia' mescolate."""
    e = {"t": "normale", "id": q["id"], "cat": q["cat"], "q": q["q"], "d": q["d"]}
    if "n" in q:                         # numeri: quattro valori sbagliati vicini a quello giusto
        n, k = q["n"], RND.randrange(5)
        st = RND.randrange(2, 7) if not q["u"] and n > 1000 else max(1, round(abs(n) * .07))
        v = [n + (i - k) * st for i in range(5)]
        e.update(a=["{:,}".format(x).replace(",", ".") + " " + q["u"] if q["u"] else str(x) for x in v], r=k)
    else:
        a = ["Vero", "Falso"] if q.get("vf") else mix(q["a"])
        e.update(a=a, r=a.index(q["a"][0]))
    return e


def pick(skip, cats=None, d=0):
    pool = [q for q in bank().values() if q["id"] not in skip and q["cat"] not in S["cfg"]["off"]]
    pool = [q for q in pool if q["id"] not in S["used"]] or pool      # prima quelle mai uscite
    pool = [q for q in pool if q["d"] >= d] or pool
    if cats and pool:                    # e le categorie meno usate nella scaletta
        low = min(cats.get(q["cat"], 0) for q in pool)
        pool = [q for q in pool if cats.get(q["cat"], 0) == low]
    return RND.choice(pool) if pool else None


def in_line():
    return {e["id"] for e in S["line"]}


def build():
    c, line, skip, cats, k = S["cfg"], [], set(), {}, 0
    pz = [t for t in PAZZE if c["types"].get(t)]
    for m, n, ogni, d in ((0, 2, 0, 0), (1, c["n"], 5, 0), (2, c["ns"], 0, 0), (3, c["nf"], 4, 2)):
        for i in range(1, n + 1):
            if pz and ogni and i % ogni == 0:
                e = pazza(pz[k % len(pz)])
                k += 1
            else:
                q = pick(skip, cats, d)
                if not q:
                    break
                skip.add(q["id"])
                cats[q["cat"]] = cats.get(q["cat"], 0) + 1
                e = entry(q)
            e["m"] = m
            line.append(e)
    S["line"] = line


# ---------- gioco ----------
def cur():
    return S["line"][S["idx"]] if 0 <= S["idx"] < len(S["line"]) else None


def pace():
    """Quanto resta ogni schermata quando la serata va da sola (secondi). None = aspetta un comando."""
    e, ph, c = cur(), S["phase"], S["cfg"]
    if ph == "lobby":                    # le iscrizioni si chiudono da sole solo con almeno due squadre
        return c["wait"] * 60 if c["wait"] and len(S["teams"]) > 1 else None
    if ph == "end":
        return 120 if c["wait"] else None
    if ph == "read":                     # il tempo di leggere la domanda ad alta voce
        t = e["q"] if e["t"] == "normale" else ". ".join(TYPES[e["t"]])
        return 2.5 + len(t) / 13
    if ph == "part":
        return 4 + len(PARTI[S["m"]][1]) / 13
    return {"closed": 2.5, "reveal": 5, "punti": 6, "rank": 8, "finem": 12}.get(ph)


def plan():
    n = pace() if S["cfg"]["auto"] and not S["pause"] else None
    S["at"] = time.time() + n if n else 0


def go(phase):
    S["phase"] = phase
    S["step"] += 1
    plan()


def secs(e):
    return SECONDI[e["d"]] + S["cfg"]["secs"]


def left():
    return max(0.0, S["end"] - time.time()) if S["phase"] in ("open", "flash") else S["left"]


def clean():
    S.update(ans={}, res={}, left=0, end=0)


def ask(i):
    clean()
    S["idx"] = i
    go("read")


def first_of(m):
    return next((i for i, e in enumerate(S["line"]) if e["m"] == m), None)


def start(m):
    """Comincia una partita: 0 prova, 1 qualificazione, 2 spareggio, 3 finale."""
    clean()
    T = S["teams"].values()
    if m > 3:
        return go("end")
    for t in T:
        if m < 2:
            t.update(att=True, fin=False, spar=False)
        else:
            t["att"] = t["spar"] if m == 2 else t["fin"]
    if first_of(m) is None or not any(t["att"] for t in T):
        if m == 2:                       # senza spareggio in finale vanno solo le qualificate
            return start(3)
        if m == 3 and S["m"] == 1:       # senza finale il podio e' quello della qualificazione
            for t in T:
                t["att"] = True
        return go("end") if m == 3 else start(m + 1)
    for t in T:
        t["pts"] = 0
    S["m"], S["idx"] = m, first_of(m) - 1
    go("part")


def finish():
    clean()
    if S["m"] == 0:
        return start(1)
    if S["m"] == 3:
        return go("end")
    tb = [t for pos, i, t in table() if t["att"]]
    q = max(1, min(S["cfg"]["q"], (len(tb) + 1) // 2)) if S["m"] == 1 else 2
    if S["m"] == 1 and first_of(2) is None and first_of(3) is None:
        return go("end")
    for i, t in enumerate(tb):
        t.update(fin=i < q, spar=S["m"] == 1 and i >= q)
    go("finem")


def last():
    n = S["idx"] + 1
    return n >= len(S["line"]) or S["line"][n]["m"] != S["m"]


def within():
    """Numero della domanda dentro la partita e totale."""
    f = first_of(S["m"])
    return S["idx"] - (f or 0), sum(e["m"] == S["m"] for e in S["line"])


def open_():
    S["left"] = secs(cur())
    S["end"] = time.time() + S["left"]
    go("open")


def close():
    S["left"] = 0
    go("closed")


def advance():
    p, e = S["phase"], cur()
    if p == "lobby":
        if not S["line"]:
            build()
        if S["line"]:
            start(0)
    elif p in ("part", "rank"):
        finish() if last() else ask(S["idx"] + 1)
    elif p == "read":
        S["used"] = ([x for x in S["used"] if x != e["id"]] + [e["id"]])[-3000:]
        if e.get("flash"):
            S["left"], S["end"] = e["flash"], time.time() + e["flash"]
            go("flash")
        else:
            open_()
    elif p == "flash":
        open_()
    elif p == "open":
        close()
    elif p == "closed":
        reveal()
    elif p == "reveal":
        go("punti")
    elif p == "punti":
        finish() if last() else go("rank") if (within()[0] + 1) % S["cfg"]["every"] == 0 else ask(S["idx"] + 1)
    elif p == "finem":
        start(S["m"] + 1)


def reveal():
    """Giusta: dal massimo al 30% secondo il tempo. Sbagliata: la meta', e chi sbaglia in fretta perde di piu'."""
    e, res = cur(), {}
    top, sec = PUNTI[e["d"]], secs(e)
    tb = [(pos, i, t["pts"]) for pos, i, t in table() if t["att"]]
    n = len(tb)
    race = n > 1 and tb[0][2] != tb[-1][2]
    where = {i: (pos - 1) / (n - 1) if n > 1 else .5 for pos, i, _ in tb}
    for p, a in S["ans"].items():
        if p not in S["teams"]:
            continue
        ok = a["v"] == e["r"]
        d = top * (1 - (1 - RESTA) * min(1, a["t"] / sec)) * (1 if ok else -ERRORE)
        if S["cfg"]["eq"] and race and p in where:
            d *= 1 - EQUO * max(0, 1 - 2 * where[p] if ok else 2 * where[p] - 1)
        res[p] = {"d": round(d), "ok": ok, "s": round(a["t"], 2)}
        S["teams"][p]["pts"] += res[p]["d"]
    old, pos = None, 0
    for i, x in enumerate(sorted(res.values(), key=lambda x: -x["d"])):
        if x["d"] != old:
            pos, old = i + 1, x["d"]
        x["pos"] = pos
    S["res"] = res
    go("reveal")


def void():
    """Domanda annullata: i punti tornano indietro."""
    if S["phase"] in ("read", "flash", "open", "closed", "reveal", "punti"):
        for p, x in S["res"].items():
            if p in S["teams"]:
                S["teams"][p]["pts"] -= x["d"]
        clean()
        go("rank")


def renew(teams):
    """Nuova serata, punti a zero."""
    for x in teams.values():
        x.update(pts=0, att=True, fin=False, spar=False)
    S.update(teams=teams, line=[], idx=-1, m=0, pause=False)
    clean()
    go("lobby")


def all_in():
    """Hanno risposto tutte le squadre collegate? Allora non serve aspettare il tempo."""
    if S["phase"] == "open":
        here = [p for p, t in S["teams"].items() if t["att"] and ONLINE.get(p)]
        if here and all(p in S["ans"] for p in here):
            close()


def clock():
    while True:
        time.sleep(.05)
        with CV:
            now = time.time()
            if S["phase"] == "open" and now > S["end"] + .35:       # un attimo di tolleranza per la rete
                close()
                changed()
            elif S["phase"] == "flash" and now > S["end"]:
                open_()
                changed()
            elif S["at"] and now > S["at"]:                         # automatico
                S["at"] = 0
                if S["phase"] == "end":
                    renew(S["teams"])
                else:
                    advance()
                changed()


def table():
    r, out, old, pos = sorted(S["teams"].items(), key=lambda x: (not x[1]["att"], -x[1]["pts"], x[1]["name"].lower())), [], None, 0
    for i, (p, t) in enumerate(r):
        if not t["att"]:
            out.append((0, p, t))
            continue
        if t["pts"] != old:
            pos, old = i + 1, t["pts"]
        out.append((pos, p, t))
    return out


# ---------- viste ----------
def common():
    e, ph = cur(), S["phase"]
    i, tot = within() if ph != "lobby" else (-1, 0)
    d = {"phase": ph, "step": S["step"], "idx": i, "tot": tot, "part": PARTI[S["m"]][0], "regola": PARTI[S["m"]][1]}
    if ph == "finem":
        n = sum(t["fin"] for t in S["teams"].values())
        d["esito"] = ("Dallo spareggio passano in finale le prime due" if S["m"] == 2 else
                      ("La prima va in finale" if n == 1 else "Le prime %d in finale" % n) + (", le altre allo spareggio" if first_of(2) is not None else ""))
    if not e or ph not in ("read", "flash", "open", "closed", "reveal", "punti"):
        return d
    t = e["t"]
    d.update(t=t, name=TYPES[t][0], rule=TYPES[t][1], cat=e["cat"], left=round(left(), 2), secs=e["flash"] if ph == "flash" else secs(e), max=PUNTI[e["d"]])
    if ph != "flash" and (ph != "read" or t == "normale"):
        d["q"] = e["q"]
    if ph in ("open", "closed", "reveal", "punti"):
        d["a"] = e["a"]
    if ph in ("reveal", "punti"):
        d["r"] = e["r"]
    return d


def view_player(pid):
    p = S["teams"].get(pid)
    if not p:
        return {"wait": True} if FRESH else {"gone": True}
    d = common()
    if d["phase"] == "read" or not S["cfg"]["phone"]:
        d.pop("q", None)                 # la domanda si legge prima sullo schermo
        if not S["cfg"]["phone"] and "a" in d:
            d["a"] = [""] * len(d["a"])
    tb = [x for x in table() if x[2]["att"]]
    up = [t for pos, i, t in tb if t["pts"] > p["pts"]] if p["att"] else []
    d["me"] = {"name": p["name"], "pts": p["pts"], "pos": next((x[0] for x in tb if x[1] == pid), 0), "of": len(tb), "att": p["att"],
               "fin": p["fin"], "spar": p["spar"], "ans": S["ans"][pid]["v"] if pid in S["ans"] else None, "res": S["res"].get(pid),
               "gap": up[-1]["pts"] - p["pts"] if up else 0, "ahead": up[-1]["name"] if up else ""}
    return d


_ip = [0, ""]


def my_ip():
    if time.time() - _ip[0] < 10:
        return _ip[1]
    ip = ""
    if sys.platform == "darwin":
        for dev in ("en0", "en1", "en2", "en3", "en4", "en5"):
            try:
                ip = subprocess.run(["ipconfig", "getifaddr", dev], capture_output=True, text=True, timeout=2).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                ip = ""
            if ip and not ip.startswith("169.254."):
                break
            ip = ""
    if not ip:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 9))
            ip = s.getsockname()[0]
        except OSError:
            ip = ""
        finally:
            s.close()
    _ip[:] = [time.time(), ip]
    return ip


def view_host():
    d, e, ph = common(), cur(), S["phase"]
    if WEB:
        d["url"] = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")
    else:
        ip = my_ip()
        d["url"] = "http://%s:%d" % (ip, PORT) if ip else ""
    d.update(fresh=FRESH, cfg=S["cfg"], types={t: x[0] for t, x in TYPES.items()})
    if e and "img" in e and (ph in ("flash", "reveal") or (ph in ("open", "closed") and not e.get("flash"))):
        d["img"] = e["img"]
    R = ph in ("reveal", "punti")
    d["teams"] = [{"id": i, "pos": pos or "–", "name": t["name"], "pts": t["pts"], "att": t["att"], "fin": t["fin"], "on": ONLINE.get(i, 0) > 0,
                   "in": i in S["ans"], "res": S["res"].get(i) if R else None, "v": S["ans"][i]["v"] if R and i in S["ans"] else None}
                  for pos, i, t in table()]
    if e and "t" in d:
        d["key"] = e["a"][e["r"]]        # solo per la regia
    n = {}
    for q in every().values():
        n.setdefault(q["cat"], [0, 0])[0] += 1
        n[q["cat"]][1] += q["id"] not in S["used"]
    d["cats"] = [{"name": c, "n": x[0], "new": x[1]} for c, x in sorted(n.items())]
    d["mine"], d["bank"] = len(S["mine"]), len(BUILTIN)
    d["pause"], d["wait"] = S["pause"], round(max(0, S["at"] - time.time()), 1) if S["at"] else 0
    return d


# ---------- comandi delle squadre ----------
def free_name(name):
    used, base, i = {p["name"].lower() for p in S["teams"].values()}, name, 2
    while name.lower() in used:
        name, i = "%s %d" % (base, i), i + 1
    return name


def new_team(name):
    """Chi arriva a partita iniziata entra in gara, ma non nello spareggio o in finale."""
    return {"name": free_name(name), "pts": 0, "att": S["phase"] == "lobby" or S["m"] < 2, "fin": False, "spar": False}


def do_player(path, b):
    if FRESH:
        return 409, {"error": "Lo schermo del quiz non è ancora aperto. Riprova tra poco."}
    if path == "/api/join":
        name = text(b.get("name"), 24)
        if not name:
            return 400, {"error": "Scrivi il nome della squadra."}
        if len(S["teams"]) >= MAX_TEAMS:
            return 409, {"error": "Siamo al completo."}
        pid = secrets.token_urlsafe(12)
        S["teams"][pid] = new_team(name)
        if S["phase"] == "lobby" and not S["at"]:
            plan()
        changed()
        return 200, {"pid": pid}
    pid = str(b.get("pid"))
    p, e = S["teams"].get(pid), cur()
    if not p:
        return 404, {"error": "Squadra non trovata."}
    if b.get("step") != S["step"]:       # tocco arrivato a fase gia' cambiata
        return 409, {"error": "Troppo tardi."}
    v = b.get("v")
    if path != "/api/answer" or S["phase"] != "open" or not p["att"] or time.time() > S["end"] + .35:
        return 409, {"error": "Troppo tardi."}
    if type(v) is not int or not 0 <= v < len(e["a"]):
        return 400, {"error": "?"}
    if pid in S["ans"]:
        return 200, {"ok": True}
    S["ans"][pid] = {"v": v, "t": max(0, secs(e) - left())}
    all_in()
    changed()
    return 200, {"ok": True}


# ---------- comandi della regia ----------
def do_host(b):
    global S, FRESH
    op = b.get("op")
    if op == "restore":                  # dopo un riavvio del server il tabellone riporta la partita
        if FRESH:
            if valid(b.get("s")):
                S = wake(b["s"])
            FRESH = False
            changed()
        return 200, {"ok": True}
    if op == "line":
        return 200, {"line": S["line"], "idx": S["idx"], "phase": S["phase"]}
    if op == "mine":
        return 200, {"mine": S["mine"]}
    if op == "find":
        w = text(b.get("w"), 60).lower().split()
        skip = {e["id"] for e in S["line"]}
        r = [q for q in every().values() if q["id"] not in skip and all(x in (q["cat"] + " " + q["q"]).lower() for x in w)]
        return 200, {"n": len(r), "r": [{"id": q["id"], "cat": q["cat"], "q": q["q"], "old": q["id"] in S["used"]} for q in r[:40]]}
    t = S["teams"].get(str(b.get("id")))
    first = S["idx"] + 1 if S["phase"] != "lobby" else 0    # prima voce della scaletta ancora modificabile
    i = as_int(b.get("i"), -1, 9999)
    free = first <= i < len(S["line"])
    if op in ("next", "void") and b.get("step") != S["step"]:
        return 200, {"ok": True}         # doppio tocco
    if op == "next":
        advance()
        if S["phase"] == "lobby":
            return 409, {"error": "Nessuna domanda disponibile: controlla categorie e tipi."}
    elif op == "void":
        void()
    elif op == "stop":                   # chiude qui la partita in corso
        if S["phase"] in ("part", "read", "punti", "rank"):
            finish()
    elif op == "new":                    # nuova serata: stesse squadre, punti a zero
        renew({} if b.get("teams") else S["teams"])
    elif op == "pause":
        S["pause"] = not S["pause"]
        plan()
    elif op == "quit" and not WEB:
        threading.Timer(.5, lambda: os.kill(os.getpid(), signal.SIGINT)).start()
    elif op == "cfg":
        c, x = S["cfg"], b.get("c") if isinstance(b.get("c"), dict) else {}
        c["n"], c["ns"], c["nf"] = as_int(x.get("n"), 1, 60), as_int(x.get("ns"), 0, 20), as_int(x.get("nf"), 0, 40)
        c["q"], c["secs"] = as_int(x.get("q"), 1, 30), as_int(x.get("secs"), 0, 60)
        c["every"] = as_int(x.get("every"), 1, 20)
        c["phone"], c["eq"] = bool(x.get("phone")), bool(x.get("eq"))
        c["auto"], c["voice"], c["wait"] = bool(x.get("auto")), bool(x.get("voice")), as_int(x.get("wait"), 0, 60)
        c["ssid"], c["wifi"] = text(x.get("ssid"), 32), text(x.get("wifi"), 63)
        c["off"] = [text(y, 30) for y in x.get("off", [])][:200] if isinstance(x.get("off"), list) else []
        ty = x.get("types") if isinstance(x.get("types"), dict) else {}
        c["types"] = {k: bool(ty.get(k)) for k in PAZZE}
        c["source"] = x.get("source") if x.get("source") in ("tutte", "mie", "pronte") else "tutte"
        plan()
    elif op == "build":
        if S["phase"] != "lobby":
            return 409, {"error": "La partita è già iniziata."}
        build()
        if not S["line"]:
            return 409, {"error": "Nessuna domanda disponibile: controlla categorie e tipi."}
    elif op in ("swap", "type") and free:
        t = b.get("t") if op == "type" else S["line"][i]["t"]
        q = pick(in_line()) if t == "normale" else None
        if t not in TYPES or (t == "normale" and not q):
            return 409, {"error": "Non ci sono altre domande."}
        S["line"][i] = dict(entry(q) if q else pazza(t), m=S["line"][i]["m"])
    elif op == "up" and free and i > first and S["line"][i - 1]["m"] == S["line"][i]["m"]:
        S["line"][i - 1], S["line"][i] = S["line"][i], S["line"][i - 1]
    elif op == "cut" and free:
        S["line"].pop(i)
    elif op == "put":
        q = every().get(str(b.get("q")))
        k = max([j for j, x in enumerate(S["line"]) if x["m"] <= 1] or [-1]) + 1
        if not q or len(S["line"]) >= MAX_LINE or k < first or (S["phase"] != "lobby" and S["m"] > 1):
            return 409, {"error": "La qualificazione è già finita."}
        S["line"].insert(k, dict(entry(q), m=1))
    elif op == "load":                   # domande proprie, una per riga
        new, bad, have = [], [], {q["id"] for q in S["mine"]}
        for k, l in enumerate(str(b.get("text") or "").splitlines(), 1):
            if not l.strip():
                continue
            try:
                q = parse_line(l)
                if q["id"] not in have:
                    have.add(q["id"])
                    new.append(q)
            except ValueError as x:
                bad.append("Riga %d: %s." % (k, x))
        room = MAX_MINE - len(S["mine"])
        S["mine"] += new[:room]
        changed()
        return 200, {"ok": len(new[:room]), "bad": bad[:8], "nbad": len(bad)}
    elif op == "del":
        S["mine"] = [q for q in S["mine"] if q["id"] != b.get("q")]
    elif op == "forget":
        S["used"] = []
    elif op == "add":
        name = text(b.get("name"), 24)
        if not name or len(S["teams"]) >= MAX_TEAMS:
            return 400, {"error": "Nome mancante o tavolo al completo."}
        S["teams"][secrets.token_urlsafe(12)] = new_team(name)
    elif op == "pts" and t:
        t["pts"] += as_int(b.get("d"), -1000, 1000)
    elif op == "name" and t:
        name = text(b.get("name"), 24)
        if name and name != t["name"]:
            t["name"] = free_name(name)
    elif op == "kick" and t:
        pid = str(b.get("id"))
        del S["teams"][pid]
        S["ans"].pop(pid, None)
        S["res"].pop(pid, None)
    else:
        return 400, {"error": "Comando non disponibile adesso."}
    changed()
    return 200, {"ok": True}


# ---------- server ----------
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 40

    def log_message(self, *a):
        pass

    def send(self, code, body, kind="application/json", cookie=None):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def boss(self):
        """Chi comanda: il Mac stesso, oppure chi ha messo il PIN (sul Mac) o la password (online)."""
        m = re.search(r"(?:^|;\s*)quizzone=([0-9a-f]+)", self.headers.get("Cookie") or "")
        if m and hmac.compare_digest(m.group(1), KEY):
            return True
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return not WEB and self.client_address[0] == "127.0.0.1" and host in ("localhost", "127.0.0.1")

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def login(self, b):
        now = time.time()
        with CV:
            FAILS[:] = [t for t in FAILS if now - t < 60]
            if len(FAILS) >= 10:
                return self.send(429, {"error": "Troppi tentativi. Aspetta un minuto."})
            ok = hmac.compare_digest(str(b.get("password", "")).strip().encode(), PIN.encode())
            if not ok:
                FAILS.append(now)
        if not ok:
            return self.send(403, {"error": "Password sbagliata." if WEB else "PIN sbagliato."})
        self.send(200, {"ok": True}, cookie="quizzone=%s; Path=/; Max-Age=2592000; HttpOnly; SameSite=Strict%s"
                  % (KEY, "; Secure" if WEB and not os.environ.get("QUIZ_HTTP") else ""))

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/":
            self.send(200, PHONE.encode(), "text/html")
        elif u.path in ("/tabellone", "/regia"):
            if self.boss():
                page = HOST.replace("%%KEY%%", KEY).replace("%%WEB%%", "1" if WEB else "").replace("%%PIN%%", "" if WEB else PIN)
                page = page.replace("%%MODE%%", u.path[1:])
                self.send(200, page.encode(), "text/html")
            else:
                self.send(200, LOGIN.replace("%%COSA%%", "Password" if WEB else "PIN della regia").encode(), "text/html")
        elif u.path == "/ping":
            self.send(200, {"ok": self.boss() and q.get("k") == KEY, "app": "quizzone"})
        elif u.path == "/backup" and self.boss() and q.get("k") == KEY:
            with CV:
                if FRESH:                # appena riavviato: non sovrascrivere la copia buona con una vuota
                    return self.send(409, {"error": "?"})
                body = json.dumps(S).encode()
            self.send(200, body)
        elif u.path == "/events":
            self.stream(q.get("pid", ""))
        elif u.path == "/host-events" and self.boss() and q.get("k") == KEY:
            self.stream(None)
        else:
            self.send(404, {"error": "?"})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= (3000000 if self.path == "/api/host" and self.boss() else 4096):
            self.close_connection = True
            return self.send(413, {"error": "?"})
        try:
            b = json.loads(self.rfile.read(n))
            assert isinstance(b, dict)
        except (ValueError, AssertionError):
            return self.send(400, {"error": "?"})
        if self.path == "/api/login":
            return self.login(b)
        with CV:
            if self.path == "/api/host":
                r = do_host(b) if self.boss() and b.get("k") == KEY else (403, {"error": "Solo dalla regia."})
            else:
                r = do_player(self.path, b)
        self.send(*r)

    def stream(self, pid):
        self.close_connection = True
        if threading.active_count() > 900:
            return self.send(503, {"error": "Troppi collegamenti."})
        self.send_response(200)
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        player, known = pid is not None, False
        if player:
            with CV:
                known = pid in S["teams"]
                if known:
                    ONLINE[pid] = ONLINE.get(pid, 0) + 1
                    changed(False)
        last = -1
        try:
            while True:
                with CV:
                    if VERSION == last:
                        CV.wait(12)
                    last = VERSION
                    d = view_player(pid) if player else view_host()
                    msg = json.dumps(d)
                self.wfile.write(("data: %s\n\n" % msg).encode())
                self.wfile.flush()
                if d.get("gone"):
                    break
        except OSError:
            pass
        finally:
            if player and known:
                with CV:
                    ONLINE[pid] -= 1
                    if ONLINE[pid] <= 0:
                        ONLINE.pop(pid)
                    changed(False)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128
    allow_reuse_address = True

    def server_bind(self):               # evita la ricerca del nome, lenta su alcuni Mac
        import socketserver
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "quizzone", self.server_address[1]

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


ICONA = '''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'''


def make_app():
    """Crea sul Mac l'app con l'icona: essendo creata qui, il Mac la apre senza avvisi. Si rifa' se quiz.py cambia."""
    import base64, plistlib, shlex, shutil, struct
    me = os.path.abspath(__file__)
    app = os.path.expanduser("~/Applications/Quizzone Matto.app")
    res, exe = os.path.join(app, "Contents/Resources"), os.path.join(app, "Contents/MacOS/quizzone")
    if me.startswith(app):
        return ""
    os.makedirs(res, exist_ok=True)
    os.makedirs(os.path.dirname(exe), exist_ok=True)
    shutil.copyfile(me, os.path.join(res, "quiz.py"))
    png = base64.b64decode(ICONA)
    with open(os.path.join(res, "icona.icns"), "wb") as f:
        f.write(b"icns" + struct.pack(">I", len(png) + 16) + b"ic09" + struct.pack(">I", len(png) + 8) + png)
    with open(os.path.join(app, "Contents/Info.plist"), "wb") as f:
        plistlib.dump({"CFBundleName": "Quizzone Matto", "CFBundleIdentifier": "it.quizzonematto.app", "CFBundleExecutable": "quizzone",
                       "CFBundleIconFile": "icona", "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0", "LSUIElement": True}, f)
    with open(exe, "w", encoding="utf-8") as f:
        f.write('#!/bin/sh\nexec %s "$(dirname "$0")/../Resources/quiz.py" >"$HOME/Library/Logs/quizzone.log" 2>&1\n' % shlex.quote(sys.executable))
    os.chmod(exe, 0o755)
    link = os.path.expanduser("~/Desktop/Quizzone Matto")
    if not os.path.lexists(link):
        os.symlink(app, link)
    return app


def already_open(port):
    """Doppio clic con il programma gia' aperto: basta riaprire la pagina."""
    import urllib.request
    try:
        o = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return json.loads(o.open("http://127.0.0.1:%d/ping" % port, timeout=1).read()).get("app") == "quizzone"
    except (OSError, ValueError):
        return False


def main():
    global PORT
    try:
        import resource
        hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
        resource.setrlimit(resource.RLIMIT_NOFILE, (2048 if hard < 0 else min(2048, hard), hard))
    except (ImportError, ValueError, OSError):
        pass
    start = int(os.environ.get("PORT") or 8090)      # la tombola usa 8080: possono stare aperte insieme
    if not WEB and already_open(start):
        print("Il Quizzone è già aperto: riapro la pagina.")
        if not os.environ.get("NO_BROWSER"):
            webbrowser.open("http://localhost:%d/tabellone" % start)
        return
    for PORT in range(start, start + (1 if WEB else 20)):
        try:
            srv = Server(("0.0.0.0", PORT), H)
            break
        except OSError:
            continue
    else:
        sys.exit("Nessuna porta libera.")
    threading.Thread(target=clock, daemon=True).start()
    if sys.platform == "darwin":         # il Mac non va in stop mentre si gioca
        try:
            subprocess.Popen(["caffeinate", "-dis", "-w", str(os.getpid())])
        except OSError:
            pass
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    if WEB:
        print("Quizzone online sulla porta", PORT, flush=True)
        return srv.serve_forever()
    page, ip = "http://localhost:%d/tabellone" % PORT, my_ip() or "?"
    print("\n  IL QUIZZONE MATTO\n\n  Schermo (su questo Mac):          %s\n  Squadre (stesso Wi-Fi):           http://%s:%d\n"
          "  Regia dal tuo telefono:           http://%s:%d/regia   PIN %s\n\n"
          "  Lascia aperta questa finestra. Per chiudere: Ctrl + C\n" % (page, ip, PORT, ip, PORT, PIN), flush=True)
    if sys.platform == "darwin" or os.environ.get("QUIZ_APP"):
        try:
            if make_app():
                print("  Dalla prossima volta: doppio clic su \"Quizzone Matto\" sulla Scrivania.\n", flush=True)
        except (OSError, ValueError) as x:
            print("  (App non creata: %s. Il quiz funziona lo stesso.)\n" % x, flush=True)
    if not os.environ.get("NO_BROWSER"):
        threading.Timer(0.6, webbrowser.open, [page]).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n  Ciao! La partita è salvata.")


PHONE = r'''<!DOCTYPE html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Il Quizzone Matto</title><link rel="icon" href="data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%20120%20124%22%20aria-hidden%3D%22true%22%3E%3Cg%20stroke%3D%22%230c1230%22%20stroke-width%3D%223.5%22%20stroke-linejoin%3D%22round%22%20stroke-linecap%3D%22round%22%3E%3Ccircle%20cx%3D%2260%22%20cy%3D%2280%22%20r%3D%2240%22%20fill%3D%22%23ffc82e%22/%3E%3Cpath%20d%3D%22M30%2046V58Q60%2042%2090%2058V46Z%22%20fill%3D%22%238b3fd9%22/%3E%3Cpath%20d%3D%22M60%208L114%2030L60%2052L6%2030Z%22%20fill%3D%22%238b3fd9%22/%3E%3Cpath%20d%3D%22M60%2030Q90%2032%20104%2040V60%22%20fill%3D%22none%22/%3E%3Ccircle%20cx%3D%22104%22%20cy%3D%2264%22%20r%3D%226%22%20fill%3D%22%23d8232f%22/%3E%3Ccircle%20cx%3D%2244%22%20cy%3D%2276%22%20r%3D%2215%22%20fill%3D%22%23fff%22/%3E%3Ccircle%20cx%3D%2277%22%20cy%3D%2274%22%20r%3D%2212%22%20fill%3D%22%23fff%22/%3E%3Cpath%20d%3D%22M34%2095Q60%20106%2088%2090Q84%20114%2060%20114Q40%20114%2034%2095Z%22%20fill%3D%22%237d0b14%22/%3E%3Cpath%20d%3D%22M58%20113C56%20103%2074%2099%2077%20108C79%20114%2076%20121%2069%20121C62%20121%2059%20118%2058%20113Z%22%20fill%3D%22%23ff7d8a%22/%3E%3C/g%3E%3Cg%20fill%3D%22%230c1230%22%20font-family%3D%22Futura%2CAvenir%20Next%2Csystem-ui%2Csans-serif%22%20font-weight%3D%22700%22%20text-anchor%3D%22middle%22%3E%3Ctext%20x%3D%2244%22%20y%3D%2284.500%22%20font-size%3D%2224%22%20transform%3D%22rotate%28-12%2044%2076%29%22%3E%3F%3C/text%3E%3Ctext%20x%3D%2277%22%20y%3D%2281%22%20font-size%3D%2220%22%20transform%3D%22rotate%2814%2077%2074%29%22%3E%21%3C/text%3E%3C/g%3E%3C/svg%3E">
<style>
:root{--blu:#1238a8;--notte:#0a1f63;--sun:#ffc82e;--ink:#0c1230;--A:#d8232f;--B:#0e8a50;--C:#c25a00;--D:#8b3fd9;--E:#c2187a;color-scheme:light}
*{box-sizing:border-box;min-width:0}[hidden]{display:none!important}
button,input,select,textarea{font:inherit;color:inherit}button{cursor:pointer;min-height:46px;border:0;border-radius:12px;padding:0 16px;font-weight:700;background:var(--notte);color:#fff}
button.go{background:var(--sun);color:var(--ink)}button:disabled{opacity:.4;cursor:default}:focus-visible{outline:3px solid #fff;outline-offset:2px}
.f,h1,h2{font-family:Futura,"Avenir Next",system-ui,Roboto,sans-serif;font-weight:700;line-height:1.05;margin:0}
.brand{display:flex;align-items:center;gap:.35em;font-size:16px;line-height:1}.brand svg{width:3em;height:3.1em;flex:none}.bn{font-family:Futura,"Avenir Next",system-ui,sans-serif;font-weight:700;font-size:1.25em;white-space:nowrap}.bm span{display:inline-block;color:var(--sun)}.by{font-size:.8em;font-weight:600;margin-top:.35em;white-space:nowrap}
.brand.big1{font-size:19px}.brand.big1 svg{width:4.4em;height:4.5em}.brand.big1 .bt{display:block;font-size:1.05em}.brand.big1 .bm{display:block;font-size:2em}.brand.big1 .by{margin-top:.5em}
.err{background:#fff;color:#b5121b;font-weight:700;border-radius:10px;padding:10px 14px}
#off{position:fixed;inset:auto 0 0;background:#fff;color:#b5121b;font-weight:700;text-align:center;padding:12px;z-index:20}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
body{margin:0;background:var(--blu);color:#fff;font:17px/1.4 "Avenir Next",Avenir,system-ui,Roboto,sans-serif;min-height:100vh;min-height:100dvh;-webkit-tap-highlight-color:transparent;overflow-x:clip}
#join{max-width:520px;margin:auto;padding:9vh 18px 40px;display:grid;gap:22px}#join p{margin:0;font-size:19px}form,label{display:grid;gap:8px;font-weight:600}form{gap:16px}
input{background:#fff;color:var(--ink);border:0;border-radius:12px;padding:0 16px;height:58px;font-size:21px;width:100%}form .go{min-height:58px;font-size:20px}
#play{min-height:100vh;min-height:100dvh;display:flex;flex-direction:column}
header{background:var(--notte);padding:10px 16px;display:flex;align-items:center;gap:12px}header b{flex:1;font-size:18px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#pos{font-size:14px;opacity:.9}#pts{font-size:26px}
#bar{height:10px;background:var(--notte)}#bar i{display:block;height:100%;width:100%;background:var(--sun);transform-origin:left}
#st{flex:1;display:flex;flex-direction:column;gap:14px;padding:16px;max-width:620px;width:100%;margin:auto}#st>p{margin:0}
.mid{flex:1;display:grid;place-content:center;justify-items:center;text-align:center;gap:14px}.mid h1{font-size:clamp(36px,11vw,56px)}.mid p{margin:0;font-size:19px;max-width:24em}.cat{font-weight:700;font-size:19px;color:var(--sun)}
.q{font-size:20px;font-weight:600;line-height:1.3}
.opts{flex:1;display:grid;gap:12px;grid-auto-rows:1fr}.opts.due{grid-template-columns:1fr 1fr}.o{min-height:76px;border-radius:16px;display:flex;align-items:center;gap:14px;text-align:left;font-size:20px;line-height:1.2;padding:10px 16px}.o i{font:700 38px/1 Futura,"Avenir Next",sans-serif;min-width:1em;text-align:center}.due .o{justify-content:center}.due .o i{font-size:72px}
.o0{background:var(--A)}.o1{background:var(--B)}.o2{background:var(--C)}.o3{background:var(--D)}.o4{background:var(--E)}.o.dim{opacity:.25!important}.o.sel{outline:5px solid #fff;outline-offset:-5px;opacity:1!important}
.vf .o{justify-content:center;font-size:34px}.vf .o i{display:none}
.buz{flex:1;border-radius:50%;aspect-ratio:1;max-width:min(82vw,56vh);width:100%;flex:none;margin:auto;background:var(--A);font:700 min(13vw,64px)/1 Futura,"Avenir Next",sans-serif;box-shadow:0 14px 0 #8d1119}.buz:active{transform:translateY(10px);box-shadow:0 4px 0 #8d1119}
.bets{display:grid;grid-template-columns:1fr 1fr;gap:12px;width:100%}.bets button{min-height:72px;font-size:28px}.bets .on,.jol.on{background:var(--sun);color:var(--ink)}
.jol{width:100%;min-height:64px;font-size:18px}
.esito{border-radius:18px;padding:26px 20px;width:100%;text-align:center}.si{background:var(--B)}.no{background:var(--A)}.ni{background:var(--notte)}.esito h1{font-size:clamp(40px,14vw,72px)}.esito p{margin:8px 0 0;font-size:19px}
</style></head><body>
<main id="join" hidden><div data-brand="big1"></div><p>Un telefono per squadra. Scegliete un nome e siete in gioco.</p>
<form id="f"><label>Nome della squadra<input id="name" maxlength="24" autocomplete="off" required></label><div class="err" id="je" role="alert" hidden></div><button class="go">Entriamo</button></form></main>
<div id="play" hidden><header><b id="nm"></b><span id="pos"></span><span class="f" id="pts"></span></header><div id="bar"><i id="bi"></i></div><main id="st" aria-live="polite"></main></div>
<div id="off" role="status" hidden></div>
<script>
const $=i=>document.getElementById(i);
function el(tag,cls,...kids){const e=document.createElement(tag);if(cls)e.className=cls;e.append(...kids.filter(k=>k!=null&&k!==''));return e}
async function post(u,b){const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});const d=await r.json();if(!r.ok)throw Error(d.error||'Errore');return d}
// Marchio: la stessa pallina matta della tombola, con il cappello da laureato e gli occhi "? !"
const LOGO=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 124" aria-hidden="true"><g stroke="#0c1230" stroke-width="3.5" stroke-linejoin="round" stroke-linecap="round"><circle cx="60" cy="80" r="40" fill="#ffc82e"/><path d="M30 46V58Q60 42 90 58V46Z" fill="#8b3fd9"/><path d="M60 8L114 30L60 52L6 30Z" fill="#8b3fd9"/><path d="M60 30Q90 32 104 40V60" fill="none"/><circle cx="104" cy="64" r="6" fill="#d8232f"/><circle cx="44" cy="76" r="15" fill="#fff"/><circle cx="77" cy="74" r="12" fill="#fff"/><path d="M34 95Q60 106 88 90Q84 114 60 114Q40 114 34 95Z" fill="#7d0b14"/><path d="M58 113C56 103 74 99 77 108C79 114 76 121 69 121C62 121 59 118 58 113Z" fill="#ff7d8a"/></g><g fill="#0c1230" font-family="Futura,Avenir Next,system-ui,sans-serif" font-weight="700" text-anchor="middle"><text x="44" y="84.500" font-size="24" transform="rotate(-12 44 76)">?</text><text x="77" y="81" font-size="20" transform="rotate(14 77 74)">!</text></g></svg>`;
function brand(cls){const b=el('div','brand '+(cls||'')),w=el('div'),n=el('div','bn'),m=el('span','bm');b.innerHTML=LOGO;[...'Matto'].forEach((x,i)=>{const s=el('span','',x);s.style.transform='rotate('+[-9,7,-6,9,-8][i]+'deg) translateY('+[0,-6,4,-5,3][i]+'%)';m.append(s)});m.setAttribute('aria-hidden','true');n.setAttribute('role','img');n.setAttribute('aria-label','Il Quizzone Matto');n.append(el('span','bt','Il Quizzone '),m);w.append(n,el('div','by','di FrancescoB e Rinox'));b.append(w);return b}
document.querySelectorAll('[data-brand]').forEach(x=>x.replaceWith(brand(x.dataset.brand)));
const num=n=>String(n).replace('-','−').replace(/\B(?=(\d{3})+$)/g,'.'),sgn=n=>(n>0?'+':'')+num(n),anno=(n,u)=>u?num(n)+' '+u:String(n),L='ABCDE',tempo=s=>s.toFixed(2).replace('.',',')+' s';
const awake=()=>{if(!document.hidden&&navigator.wakeLock)navigator.wakeLock.request('screen').catch(()=>{})};document.addEventListener('visibilitychange',awake);document.addEventListener('click',awake,{once:true});awake();
const store={get(k){try{return localStorage.getItem('quizzone-'+k)}catch(e){return null}},set(k,v){try{v==null?localStorage.removeItem('quizzone-'+k):localStorage.setItem('quizzone-'+k,v)}catch(e){}}};
const mineQr=/^#s=([\w-]{10,40})$/.exec(location.hash);if(mineQr){store.set('pid',mineQr[1]);history.replaceState(null,'','/')}
const PERSO='Collegamento perso. Controlla la connessione, riprovo da solo…';
let pid=store.get('pid'),es,D,heard=0,fine=0,shown='',sent=null,draft='';
function showJoin(){D=null;shown='';$('play').hidden=true;$('join').hidden=false;$('off').hidden=true;$('name').value=store.get('name')||''}
function open_(){if(es)es.close();if(!pid)return showJoin();heard=Date.now();es=new EventSource('/events?pid='+encodeURIComponent(pid));
 es.onmessage=e=>{heard=Date.now();const d=JSON.parse(e.data);if(d.wait===true){$('off').textContent='Aspetto lo schermo del quiz…';$('off').hidden=false;return}$('off').hidden=true;if(d.gone){es.close();pid=null;store.set('pid',null);return showJoin()}
  fine=d.phase==='open'||d.phase==='flash'?performance.now()+d.left*1000:0;if(!D||D.step!==d.step){sent=null;draft=''}D=d;draw()};
 es.onerror=()=>{if(pid){$('off').textContent=PERSO;$('off').hidden=false}}}
setInterval(()=>{if(pid&&Date.now()-heard>28000)open_()},4000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&pid)open_()});
$('f').onsubmit=async e=>{e.preventDefault();$('je').hidden=true;try{const name=$('name').value;const r=await post('/api/join',{name});pid=r.pid;store.set('pid',pid);store.set('name',name);open_()}catch(x){$('je').textContent=x instanceof TypeError?'Non raggiungo il quiz. Controlla la connessione.':x.message;$('je').hidden=false}};
const act=(u,b)=>post('/api/'+u,{pid,step:D.step,...b});
function buzzz(p){if(navigator.vibrate)navigator.vibrate(p)}
function tick(){const o=fine?Math.max(0,(fine-performance.now())/1000/D.secs):0;$('bi').style.transform='scaleX('+Math.min(1,o)+')';requestAnimationFrame(tick)}
function mid(...k){return el('div','mid',...k)}const h=t=>el('h1','',t),p=t=>el('p','',t);
async function rispondi(v){if(sent!==null)return;sent=v;buzzz(40);draw(1);try{await act('answer',{v})}catch(x){if(x instanceof TypeError){sent=null;draw(1)}}}
function draw(force){const m=D.me,k=JSON.stringify({...D,left:0});$('join').hidden=true;$('play').hidden=false;$('nm').textContent=m.name;$('pts').textContent=num(m.pts);$('pos').textContent=m.pos&&D.idx>=0&&m.of>1?m.pos+'º su '+m.of:'';
 if(k===shown&&!force)return;const ph=D.phase,prima=shown&&JSON.parse(shown);shown=k;const S=$('st'),put=(...x)=>S.replaceChildren(...x.filter(Boolean)),dom=D.q?el('p','q',D.q):'',paz=D.t&&D.t!=='normale';
 if(ph==='lobby')return put(mid(h('Siete dentro!'),p('Guardate lo schermo: si comincia tra poco.')));
 if(ph==='end'){put(mid(el('span','cat','Fine della serata'),h(m.pos===1?'Avete vinto!':m.pos?m.pos+'º in finale':'Grazie!'),p(m.pos?num(m.pts)+' punti in finale.':'Questa volta la finale è andata alle altre. Alla prossima!')));if(m.pos===1)buzzz([200,100,200,100,400]);return}
 if(!m.att)return put(mid(el('span','cat',D.part),h(m.fin?'Siete in finale!':'Fate il tifo'),p(m.fin?'Questo spareggio è per le altre squadre. Riposatevi.':'La vostra gara finisce qui.')));
 if(ph==='part')return put(mid(el('span','cat','Si gioca'),h(D.part),p(D.regola)));
 if(ph==='read')return put(mid(el('span','cat',D.cat),h(paz?'Domanda pazza':'Occhio allo schermo'),p(paz?D.rule:'Le risposte e il tempo partono insieme.')));
 if(ph==='flash')return put(mid(h('Guardate bene!'),p('L’immagine sparisce tra pochi secondi.')));
 if(ph==='open'||ph==='closed'){const op=ph==='open',s=m.ans!==null?m.ans:sent,o=el('div','opts'+(D.a[0]?'':' due'),...D.a.map((t,i)=>{const b=el('button','o o'+i+(s===i?' sel':s!==null||!op?' dim':''),el('i','',L[i]),t);b.disabled=s!==null||!op;if(!t)b.setAttribute('aria-label','Risposta '+L[i]);b.onclick=()=>rispondi(i);return b}));
  return put(dom,o,p(s!==null?'Risposta inviata, non si cambia più.':op?'':'Tempo scaduto.'))}
 if(ph==='reveal'||ph==='punti'){const r=m.res,giu=D.a&&D.a[D.r]?D.a[D.r]:'la '+L[D.r];if(prima&&prima.phase==='closed'&&r&&r.ok)buzzz([80,60,80]);
  return put(mid(el('div','esito '+(r?r.ok?'si':'no':'ni'),h(r?sgn(r.d):'0'),p(r?(r.ok?'Risposta giusta':'Risposta sbagliata')+' in '+tempo(r.s):'Non avete risposto: niente guadagnato, niente perso.')),r&&r.ok?'':p('Risposta giusta: '+giu),ph==='punti'&&r&&r.pos?p(r.pos+'º su questa domanda.'):'',m.pos>1&&m.ahead?p(m.pos+'º in classifica, a '+num(m.gap)+' punti da '+m.ahead+'.'):m.of>1&&m.pts>0?p('Siete in testa!'):''))}
 if(ph==='rank')return put(mid(el('span','cat','Classifica generale'),h(m.pos+'º posto'),p(num(m.pts)+' punti'+(m.ahead?', a '+num(m.gap)+' da '+m.ahead:''))));
 if(ph==='finem')return put(mid(el('span','cat','Fine: '+D.part),h(m.fin?'Siete in finale!':m.spar?'Spareggio!':'Eliminati'),p(m.fin?'Avete chiuso al '+m.pos+'º posto.':m.spar?m.pos+'º posto: avete ancora una possibilità, si riparte da zero.':m.pos+'º posto: questa volta non basta.')));
}
open_();tick();
</script></body></html>'''

LOGIN = r'''<!DOCTYPE html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Regia del Quizzone</title><style>body{margin:0;min-height:100vh;display:grid;place-content:center;background:#1238a8;color:#fff;font:18px/1.4 "Avenir Next",system-ui,sans-serif}form{display:grid;gap:14px;width:min(86vw,360px)}h1{margin:0;font:700 40px/1 Futura,"Avenir Next",sans-serif}label{display:grid;gap:6px;font-weight:600}input,button{font:inherit;height:52px;border:0;border-radius:12px;padding:0 14px}button{background:#ffc82e;color:#0c1230;font-weight:700}#e{font-weight:700}</style></head><body><form id="f"><h1>Il Quizzone Matto</h1><label>%%COSA%%<input id="p" type="password" autocomplete="current-password" required></label><button>Entra</button><div id="e" role="alert"></div></form><script>
document.getElementById('f').onsubmit=async e=>{e.preventDefault();const o=document.getElementById('e');try{const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:document.getElementById('p').value})});if(r.ok)location.reload();else o.textContent=(await r.json()).error}catch(x){o.textContent='Connessione assente. Riprova.'}}
</script></body></html>'''

HOST = r'''<!DOCTYPE html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Il Quizzone Matto</title><link rel="icon" href="data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%20120%20124%22%20aria-hidden%3D%22true%22%3E%3Cg%20stroke%3D%22%230c1230%22%20stroke-width%3D%223.5%22%20stroke-linejoin%3D%22round%22%20stroke-linecap%3D%22round%22%3E%3Ccircle%20cx%3D%2260%22%20cy%3D%2280%22%20r%3D%2240%22%20fill%3D%22%23ffc82e%22/%3E%3Cpath%20d%3D%22M30%2046V58Q60%2042%2090%2058V46Z%22%20fill%3D%22%238b3fd9%22/%3E%3Cpath%20d%3D%22M60%208L114%2030L60%2052L6%2030Z%22%20fill%3D%22%238b3fd9%22/%3E%3Cpath%20d%3D%22M60%2030Q90%2032%20104%2040V60%22%20fill%3D%22none%22/%3E%3Ccircle%20cx%3D%22104%22%20cy%3D%2264%22%20r%3D%226%22%20fill%3D%22%23d8232f%22/%3E%3Ccircle%20cx%3D%2244%22%20cy%3D%2276%22%20r%3D%2215%22%20fill%3D%22%23fff%22/%3E%3Ccircle%20cx%3D%2277%22%20cy%3D%2274%22%20r%3D%2212%22%20fill%3D%22%23fff%22/%3E%3Cpath%20d%3D%22M34%2095Q60%20106%2088%2090Q84%20114%2060%20114Q40%20114%2034%2095Z%22%20fill%3D%22%237d0b14%22/%3E%3Cpath%20d%3D%22M58%20113C56%20103%2074%2099%2077%20108C79%20114%2076%20121%2069%20121C62%20121%2059%20118%2058%20113Z%22%20fill%3D%22%23ff7d8a%22/%3E%3C/g%3E%3Cg%20fill%3D%22%230c1230%22%20font-family%3D%22Futura%2CAvenir%20Next%2Csystem-ui%2Csans-serif%22%20font-weight%3D%22700%22%20text-anchor%3D%22middle%22%3E%3Ctext%20x%3D%2244%22%20y%3D%2284.500%22%20font-size%3D%2224%22%20transform%3D%22rotate%28-12%2044%2076%29%22%3E%3F%3C/text%3E%3Ctext%20x%3D%2277%22%20y%3D%2281%22%20font-size%3D%2220%22%20transform%3D%22rotate%2814%2077%2074%29%22%3E%21%3C/text%3E%3C/g%3E%3C/svg%3E">
<style>
:root{--blu:#1238a8;--notte:#0a1f63;--sun:#ffc82e;--ink:#0c1230;--A:#d8232f;--B:#0e8a50;--C:#c25a00;--D:#8b3fd9;--E:#c2187a;color-scheme:light}
*{box-sizing:border-box;min-width:0}[hidden]{display:none!important}
button,input,select,textarea{font:inherit;color:inherit}button{cursor:pointer;min-height:46px;border:0;border-radius:12px;padding:0 16px;font-weight:700;background:var(--notte);color:#fff}
button.go{background:var(--sun);color:var(--ink)}button:disabled{opacity:.4;cursor:default}:focus-visible{outline:3px solid #fff;outline-offset:2px}
.f,h1,h2{font-family:Futura,"Avenir Next",system-ui,Roboto,sans-serif;font-weight:700;line-height:1.05;margin:0}
.brand{display:flex;align-items:center;gap:.35em;font-size:16px;line-height:1}.brand svg{width:3em;height:3.1em;flex:none}.bn{font-family:Futura,"Avenir Next",system-ui,sans-serif;font-weight:700;font-size:1.25em;white-space:nowrap}.bm span{display:inline-block;color:var(--sun)}.by{font-size:.8em;font-weight:600;margin-top:.35em;white-space:nowrap}
.brand.big1{font-size:19px}.brand.big1 svg{width:4.4em;height:4.5em}.brand.big1 .bt{display:block;font-size:1.05em}.brand.big1 .bm{display:block;font-size:2em}.brand.big1 .by{margin-top:.5em}
.err{background:#fff;color:#b5121b;font-weight:700;border-radius:10px;padding:10px 14px}
#off{position:fixed;inset:auto 0 0;background:#fff;color:#b5121b;font-weight:700;text-align:center;padding:12px;z-index:20}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
body{margin:0;background:var(--blu);color:#fff;font:17px/1.4 "Avenir Next",Avenir,system-ui,sans-serif}
input:not([type=checkbox]),select,textarea{background:#fff;color:var(--ink);border:0;border-radius:9px;padding:0 12px;height:44px;width:100%;font-size:16px}textarea{height:150px;padding:10px 12px;font-size:15px}input[type=checkbox]{width:22px;height:22px;flex:none;accent-color:var(--sun)}
/* schermo grande */
.tabellone{height:100vh;overflow:hidden}.tabellone #scr{height:100vh;display:grid;grid-template-rows:auto minmax(0,1fr) auto}
#top{display:flex;align-items:center;gap:2vw;padding:1.6vh 2vw;background:var(--notte)}#top .brand{font-size:min(2vh,1.7vw);flex:1}#top .inf{font:700 min(3.4vh,2.6vw)/1 Futura,"Avenir Next",sans-serif;white-space:nowrap}#clk{width:min(9vh,8vw);height:min(9vh,8vw);border-radius:50%;background:var(--sun);color:var(--ink);display:grid;place-items:center;font-size:min(5vh,4.4vw)}#clk.fine{background:var(--A);color:#fff}
#tb{height:1.4vh;background:var(--notte)}#tb i{display:block;height:100%;background:var(--sun);transform-origin:left;transform:scaleX(0)}
#stage{padding:3vh 3vw;display:flex;flex-direction:column;gap:3vh;min-height:0;overflow:hidden}
#ctl{display:flex;gap:10px;align-items:center;padding:1vh 2vw;background:var(--notte)}#ctl button{background:var(--blu);min-height:42px}#ctl button.go{background:var(--sun)}#ctl span{flex:1;font-size:15px}
.cen{flex:1;display:grid;place-content:center;justify-items:center;text-align:center;gap:3vh}.cen h1{font-size:min(17vh,11vw)}.cen p{margin:0;font-size:min(4.2vh,2.8vw);max-width:32em;line-height:1.35}.cat{color:var(--sun);font:700 min(5vh,3.4vw)/1.1 Futura,"Avenir Next",sans-serif}
.dom{font:700 min(7.2vh,4.4vw)/1.18 Futura,"Avenir Next",sans-serif;text-align:center;text-wrap:balance;margin:0}.dom.lunga{font-size:min(5.4vh,3.3vw)}.dom.sola{margin:auto}
.opts{flex:1;display:grid;grid-template-columns:1fr 1fr;grid-auto-rows:1fr;gap:2vh 1.6vw;min-height:0}.o{border-radius:20px;display:flex;align-items:center;gap:1.4vw;padding:1vh 2vw;font-size:min(5vh,3vw);font-weight:700;line-height:1.12;position:relative;transition:opacity .4s}.o i{font:700 min(9vh,5vw)/1 Futura,"Avenir Next",sans-serif;opacity:.9}.o b{margin-left:auto;font:700 min(6vh,4vw)/1 Futura,"Avenir Next",sans-serif}
.vf .o{font-size:min(9vh,6vw);justify-content:center}.vf .o i{display:none}.vf .o b{margin-left:.6em}.o0{background:var(--A)}.o1{background:var(--B)}.o2{background:var(--C)}.o3{background:var(--D)}.o4{background:var(--E)}.cinque{grid-template-columns:1fr;gap:1.3vh}.cinque .o{font-size:min(4.6vh,2.9vw);padding:0 2vw;border-radius:14px}.cinque .o i{font-size:min(6.4vh,4vw);min-width:1.1em}.cinque .o b{font-size:min(4.6vh,3vw)}.duo{flex:1;display:grid;grid-template-columns:1.25fr 1fr;gap:2vw;min-height:0}.img{background:#fff;border-radius:20px;min-height:0;display:grid;place-items:center;overflow:hidden}.img svg{width:100%;height:100%;display:block}.img.sola{flex:1}.rk .q{color:#a9f0c6}.rk .meno{color:#ffb3b0}.rk .taglio{outline:3px solid var(--sun);outline-offset:-3px}.rk .t{font-size:.72em;opacity:.85}.o.dim{opacity:.22}.o.win{outline:8px solid var(--sun);animation:pop .5s}@keyframes pop{40%{transform:scale(1.04)}}
.chips{display:flex;flex-wrap:wrap;gap:1vh .8vw;justify-content:center;max-height:15vh;overflow:hidden}.chips span{background:var(--notte);border-radius:30px;padding:.6vh 1.1vw;font-size:min(2.7vh,1.7vw);font-weight:700;white-space:nowrap}.chips .on{background:var(--sun);color:var(--ink)}.chips .up{background:var(--B)}.chips .giu{background:var(--A)}.chips .off{opacity:.45}
.sol{font-size:min(20vh,12vw)!important;color:var(--sun)}.sol.t{font-size:min(12vh,7.4vw)!important}
.lob{flex:1;display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4vw;align-items:center}.lob .brand.big1{font-size:min(4.6vh,2.7vw)}.lob p{font-size:min(3.6vh,2.1vw);max-width:26em;margin:3vh 0}.lob .chips{justify-content:start;max-height:26vh}
.qrs{display:flex;gap:2vw}.qb{width:min(56vh,34vw)}.qrs.due .qb{width:min(44vh,25vw)}.qb h2{font-size:min(3.4vh,2vw);margin-bottom:1vh}.qb .b{background:#fff;border-radius:16px;padding:6px;line-height:0}.qb svg{width:100%;height:auto}.qb p{margin:1vh 0 0;font-size:min(2.8vh,1.6vw);font-weight:700;overflow-wrap:anywhere}
.rk{flex:1;display:grid;grid-auto-rows:minmax(0,1fr);gap:1.1vh;min-height:0;max-height:72vh}.rk.due{grid-template-columns:1fr 1fr;grid-template-rows:repeat(var(--r),minmax(0,1fr));grid-auto-flow:column;column-gap:2vw}.rk div{position:relative;display:flex;align-items:center;gap:1.4vw;padding:0 1.6vw;background:var(--notte);border-radius:12px;font:700 min(4.4vh,2.6vw)/1.1 Futura,"Avenir Next",sans-serif;overflow:hidden;max-height:11vh}.rk div::before{content:"";position:absolute;inset:0;width:var(--w,0%);background:#2c5be0;transform-origin:left;animation:cresci .8s}@keyframes cresci{from{transform:scaleX(0)}}.rk div>*{position:relative}.rk .n{flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.rk .uno::before{background:var(--sun)}.rk .uno>*{color:var(--ink)}
.pod{flex:1;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1.4vw;align-items:end;max-width:1300px;width:100%;margin:auto;min-height:0}.pod div{border-radius:18px 18px 0 0;padding:2.4vh 1vw;text-align:center;display:grid;align-content:start;gap:1vh;animation:sali .7s both}.pod .p1{order:2;height:56vh;background:var(--sun);color:var(--ink);animation-delay:4s}.pod .p2{order:1;height:42vh;background:#2c5be0;animation-delay:2.2s}.pod .p3{order:3;height:32vh;background:var(--notte);animation-delay:.5s}@keyframes sali{from{transform:translateY(110%)}}.pod b{font:700 min(5.4vh,3.2vw)/1.1 Futura,"Avenir Next",sans-serif;overflow-wrap:anywhere}.pod i{font:700 min(10vh,6vw)/1 Futura,"Avenir Next",sans-serif}.pod span{font-size:min(3.4vh,2.1vw);font-weight:700}
/* regia: pannello sullo schermo, pagina intera sul telefono */
.regia #scr{display:none}.tabellone #reg{position:fixed;inset:0 0 0 auto;width:min(560px,94vw);background:var(--notte);overflow:auto;z-index:8;padding:18px;box-shadow:-20px 0 60px #0008}.regia #reg{max-width:640px;margin:auto;padding:14px 14px 60px}.regia #rx,.tabellone #cmd{display:none}
#reg{display:grid;gap:14px;align-content:start}#reg h2{font-size:22px}.rh{display:flex;align-items:center;justify-content:space-between;gap:10px}.tabellone #reg button:not(.go){background:var(--blu)}
#cmd{position:sticky;top:0;z-index:3;background:var(--blu);padding:8px 0 12px;display:grid;gap:10px}#cmd .go{min-height:84px;font-size:25px}.sl{background:var(--notte);border-radius:14px;padding:14px 16px}.sl p{margin:4px 0 0}.sl .k{font-size:22px;font-weight:700;color:var(--sun)}.r{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.r>button{flex:1}.bok{background:var(--B)!important;min-height:64px}.bko{background:var(--A)!important;min-height:64px}
details{background:var(--notte);border-radius:14px;padding:4px 16px}.tabellone details{border-top:1px solid #3450a5;border-radius:0;padding:4px 0}details[open]{padding-bottom:16px}summary{cursor:pointer;font-weight:700;font-size:18px;min-height:46px;display:flex;align-items:center}details>*+*{margin-top:10px}.regia details button:not(.go){background:var(--blu)}
label{display:grid;gap:4px;font-size:15px;font-weight:600}label.k{display:flex;gap:10px;align-items:center;min-height:36px;font-weight:500}.g2{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:4px 12px}.g2.st{gap:10px 12px;align-items:end}small{font-size:14px;opacity:.9}
ol,ul{list-style:none;margin:0;padding:0}#tl li,#ln li,#mn li,#fr li{padding:8px 0;border-top:1px solid #3450a5}#tl .r b{flex:1 1 100%;font-size:17px}#tl .r span{flex:1}#tl button,#ln button,#mn button,#fr button{flex:none;min-height:40px;padding:0 12px}#tl .x{opacity:.6}#ln p,#mn p,#fr p{margin:0 0 6px}#ln .fatta{opacity:.45}#ln select{width:auto;flex:1;height:40px}
#qp{position:fixed;inset:0;z-index:12;background:var(--notte);display:grid;place-content:center;justify-items:center;gap:16px;text-align:center;padding:16px}#qp .b{background:#fff;border-radius:14px;padding:6px;line-height:0;width:min(74vw,60vh)}#qp svg{width:100%;height:auto}
@media(max-width:800px){.tabellone{height:auto;overflow:auto}.tabellone #scr{height:auto;min-height:100vh}.lob{grid-template-columns:1fr}.lob .brand.big1{font-size:19px}.lob p{font-size:18px}.qrs,.qrs.due{flex-wrap:wrap}.qrs .qb,.qrs.due .qb{width:min(100%,380px)}.qb h2{font-size:20px}.qb p,.chips span{font-size:16px}.chips span{padding:4px 12px}#top .brand .by{display:none}#top .brand{font-size:11px}#ctl{flex-wrap:wrap}.dom,.dom.lunga{font-size:26px}.o{font-size:19px;min-height:84px;padding:8px 12px}.cen p{font-size:19px}.cen h1{font-size:46px}.cat{font-size:22px}.rk div{font-size:18px;min-height:44px}#top .inf{font-size:16px}#clk{width:48px;height:48px;font-size:24px}}
</style></head><body class="%%MODE%%">
<div id="scr"><div><div id="top"><div data-brand=""></div><span class="inf" id="ic"></span><span class="inf" id="iq"></span><div id="clk" class="f" style="visibility:hidden"></div></div><div id="tb"><i id="tbi"></i></div></div><main id="stage"></main>
<div id="ctl"><button class="go" id="nx"></button><button id="pz"></button><span id="hint" role="status"></span><button id="snd"></button><button id="full">Schermo intero</button><button id="ro">Regia</button></div></div>
<aside id="reg" hidden><div class="rh"><h2>Regia</h2><button id="rx">Chiudi</button></div>
<section id="cmd"><div class="sl" id="sl"></div><button class="go" id="nx2"></button><button id="pz2"></button></section>
<div class="err" id="re" role="alert" hidden></div>
<div class="r"><button id="vo">Annulla la domanda</button><button id="fi">Chiudi questa partita</button><button id="nw">Nuova partita</button></div>
<details open><summary id="tsum">Squadre</summary><ul id="tl"></ul><form class="r" id="ta"><input id="tn" maxlength="24" placeholder="Aggiungi una squadra" aria-label="Nome della squadra" style="flex:1;width:auto"><button>Aggiungi</button></form></details>
<details><summary>Partita</summary><form id="cf"><div class="g2 st"><label>Domande di qualificazione<input id="c_n" type="number" min="1" max="60"></label><label>Domande di spareggio<input id="c_ns" type="number" min="0" max="20"></label><label>Domande di finale<input id="c_nf" type="number" min="0" max="40"></label><label>Squadre in finale<input id="c_q" type="number" min="1" max="30"></label><label>Classifica generale ogni… domande<input id="c_every" type="number" min="1" max="20"></label><label>Secondi in più per rispondere<input id="c_secs" type="number" min="0" max="60"></label><label>Da quali domande<select id="c_source"><option value="tutte">Pronte e mie</option><option value="mie">Solo le mie</option><option value="pronte">Solo quelle pronte</option></select></label></div>
<label class="k"><input type="checkbox" id="c_auto">Va avanti da sola, senza presentatore</label><label class="k"><input type="checkbox" id="c_voice">Una voce legge le domande e i risultati</label><label>Minuti per iscriversi, poi parte da sola <small>(0 = parte quando premi Inizia)</small><input id="c_wait" type="number" min="0" max="60"></label>
<p style="margin-bottom:0"><b>Domande pazze</b></p><div class="g2" id="c_types"></div><p style="margin-bottom:0"><b>Categorie</b> <small>(tra parentesi quelle mai uscite)</small></p><div class="g2" id="c_cats"></div>
<label class="k"><input type="checkbox" id="c_phone">Domanda e risposte anche sui telefoni</label><label class="k"><input type="checkbox" id="c_eq">Equo compenso (freno a chi è primo, aiuto a chi è ultimo)</label>
<div class="g2 st"><label>Nome del Wi‑Fi (per il QR)<input id="c_ssid" maxlength="32" autocomplete="off"></label><label>Password del Wi‑Fi dei clienti<input id="c_wifi" maxlength="63" autocomplete="off"></label></div></form><div class="r"><button id="fo">Dimentica le domande già uscite</button></div></details>
<details id="dl"><summary>Scaletta</summary><small>Qui si leggono le domande: aprila lontano dallo schermo grande.</small><div class="r"><button class="go" id="bu">Prepara una scaletta nuova</button></div><ol id="ln"></ol><label>Cerca una domanda da aggiungere<input id="fw" autocomplete="off" placeholder="Parola o categoria"></label><ul id="fr"></ul></details>
<details id="dm"><summary id="msum">Le mie domande</summary><form id="qa"><small>Una per riga, la prima risposta è quella giusta. Puoi incollare anche tre o più colonne da Excel.<br>Storia | Chi fondò Roma? | Romolo | Remo | Enea | Numa | Anco Marzio<br>Scienza | Il Sole è una stella | Vero<br>Storia | In che anno nacque la Repubblica? | #1946</small><label style="margin-top:8px">Domande<textarea id="qt" spellcheck="false"></textarea></label><div id="qm" role="status"></div><button class="go" style="margin-top:8px">Salva le domande</button></form><ul id="mn"></ul></details>
<details id="dp"><summary>Regia dal telefono</summary><p id="rp"></p><button id="pin" hidden>Mostra il PIN</button></details><button id="qt0" hidden></button></aside>
<div id="qp" role="dialog" aria-modal="true" hidden><h2 id="qn"></h2><div class="b"></div><span>Per rientrare con lo stesso punteggio da un altro telefono</span><button class="go" id="qk">Fatto</button></div>
<div id="off" role="status" hidden>Collegamento perso, riprovo…</div>
<script>
//---------------------------------------------------------------------
//
// QR Code Generator for JavaScript
//
// Copyright (c) 2009 Kazuhiko Arase
//
// URL: http://www.d-project.com/
//
// Licensed under the MIT license:
//  http://www.opensource.org/licenses/mit-license.php
//
// The word 'QR Code' is registered trademark of
// DENSO WAVE INCORPORATED
//  http://www.denso-wave.com/qrcode/faqpatent-e.html
//
//---------------------------------------------------------------------

var qrcode = function() {

  //---------------------------------------------------------------------
  // qrcode
  //---------------------------------------------------------------------

  /**
   * qrcode
   * @param typeNumber 1 to 40
   * @param errorCorrectionLevel 'L','M','Q','H'
   */
  var qrcode = function(typeNumber, errorCorrectionLevel) {

    var PAD0 = 0xEC;
    var PAD1 = 0x11;

    var _typeNumber = typeNumber;
    var _errorCorrectionLevel = QRErrorCorrectionLevel[errorCorrectionLevel];
    var _modules = null;
    var _moduleCount = 0;
    var _dataCache = null;
    var _dataList = [];

    var _this = {};

    var makeImpl = function(test, maskPattern) {

      _moduleCount = _typeNumber * 4 + 17;
      _modules = function(moduleCount) {
        var modules = new Array(moduleCount);
        for (var row = 0; row < moduleCount; row += 1) {
          modules[row] = new Array(moduleCount);
          for (var col = 0; col < moduleCount; col += 1) {
            modules[row][col] = null;
          }
        }
        return modules;
      }(_moduleCount);

      setupPositionProbePattern(0, 0);
      setupPositionProbePattern(_moduleCount - 7, 0);
      setupPositionProbePattern(0, _moduleCount - 7);
      setupPositionAdjustPattern();
      setupTimingPattern();
      setupTypeInfo(test, maskPattern);

      if (_typeNumber >= 7) {
        setupTypeNumber(test);
      }

      if (_dataCache == null) {
        _dataCache = createData(_typeNumber, _errorCorrectionLevel, _dataList);
      }

      mapData(_dataCache, maskPattern);
    };

    var setupPositionProbePattern = function(row, col) {

      for (var r = -1; r <= 7; r += 1) {

        if (row + r <= -1 || _moduleCount <= row + r) continue;

        for (var c = -1; c <= 7; c += 1) {

          if (col + c <= -1 || _moduleCount <= col + c) continue;

          if ( (0 <= r && r <= 6 && (c == 0 || c == 6) )
              || (0 <= c && c <= 6 && (r == 0 || r == 6) )
              || (2 <= r && r <= 4 && 2 <= c && c <= 4) ) {
            _modules[row + r][col + c] = true;
          } else {
            _modules[row + r][col + c] = false;
          }
        }
      }
    };

    var getBestMaskPattern = function() {

      var minLostPoint = 0;
      var pattern = 0;

      for (var i = 0; i < 8; i += 1) {

        makeImpl(true, i);

        var lostPoint = QRUtil.getLostPoint(_this);

        if (i == 0 || minLostPoint > lostPoint) {
          minLostPoint = lostPoint;
          pattern = i;
        }
      }

      return pattern;
    };

    var setupTimingPattern = function() {

      for (var r = 8; r < _moduleCount - 8; r += 1) {
        if (_modules[r][6] != null) {
          continue;
        }
        _modules[r][6] = (r % 2 == 0);
      }

      for (var c = 8; c < _moduleCount - 8; c += 1) {
        if (_modules[6][c] != null) {
          continue;
        }
        _modules[6][c] = (c % 2 == 0);
      }
    };

    var setupPositionAdjustPattern = function() {

      var pos = QRUtil.getPatternPosition(_typeNumber);

      for (var i = 0; i < pos.length; i += 1) {

        for (var j = 0; j < pos.length; j += 1) {

          var row = pos[i];
          var col = pos[j];

          if (_modules[row][col] != null) {
            continue;
          }

          for (var r = -2; r <= 2; r += 1) {

            for (var c = -2; c <= 2; c += 1) {

              if (r == -2 || r == 2 || c == -2 || c == 2
                  || (r == 0 && c == 0) ) {
                _modules[row + r][col + c] = true;
              } else {
                _modules[row + r][col + c] = false;
              }
            }
          }
        }
      }
    };

    var setupTypeNumber = function(test) {

      var bits = QRUtil.getBCHTypeNumber(_typeNumber);

      for (var i = 0; i < 18; i += 1) {
        var mod = (!test && ( (bits >> i) & 1) == 1);
        _modules[Math.floor(i / 3)][i % 3 + _moduleCount - 8 - 3] = mod;
      }

      for (var i = 0; i < 18; i += 1) {
        var mod = (!test && ( (bits >> i) & 1) == 1);
        _modules[i % 3 + _moduleCount - 8 - 3][Math.floor(i / 3)] = mod;
      }
    };

    var setupTypeInfo = function(test, maskPattern) {

      var data = (_errorCorrectionLevel << 3) | maskPattern;
      var bits = QRUtil.getBCHTypeInfo(data);

      // vertical
      for (var i = 0; i < 15; i += 1) {

        var mod = (!test && ( (bits >> i) & 1) == 1);

        if (i < 6) {
          _modules[i][8] = mod;
        } else if (i < 8) {
          _modules[i + 1][8] = mod;
        } else {
          _modules[_moduleCount - 15 + i][8] = mod;
        }
      }

      // horizontal
      for (var i = 0; i < 15; i += 1) {

        var mod = (!test && ( (bits >> i) & 1) == 1);

        if (i < 8) {
          _modules[8][_moduleCount - i - 1] = mod;
        } else if (i < 9) {
          _modules[8][15 - i - 1 + 1] = mod;
        } else {
          _modules[8][15 - i - 1] = mod;
        }
      }

      // fixed module
      _modules[_moduleCount - 8][8] = (!test);
    };

    var mapData = function(data, maskPattern) {

      var inc = -1;
      var row = _moduleCount - 1;
      var bitIndex = 7;
      var byteIndex = 0;
      var maskFunc = QRUtil.getMaskFunction(maskPattern);

      for (var col = _moduleCount - 1; col > 0; col -= 2) {

        if (col == 6) col -= 1;

        while (true) {

          for (var c = 0; c < 2; c += 1) {

            if (_modules[row][col - c] == null) {

              var dark = false;

              if (byteIndex < data.length) {
                dark = ( ( (data[byteIndex] >>> bitIndex) & 1) == 1);
              }

              var mask = maskFunc(row, col - c);

              if (mask) {
                dark = !dark;
              }

              _modules[row][col - c] = dark;
              bitIndex -= 1;

              if (bitIndex == -1) {
                byteIndex += 1;
                bitIndex = 7;
              }
            }
          }

          row += inc;

          if (row < 0 || _moduleCount <= row) {
            row -= inc;
            inc = -inc;
            break;
          }
        }
      }
    };

    var createBytes = function(buffer, rsBlocks) {

      var offset = 0;

      var maxDcCount = 0;
      var maxEcCount = 0;

      var dcdata = new Array(rsBlocks.length);
      var ecdata = new Array(rsBlocks.length);

      for (var r = 0; r < rsBlocks.length; r += 1) {

        var dcCount = rsBlocks[r].dataCount;
        var ecCount = rsBlocks[r].totalCount - dcCount;

        maxDcCount = Math.max(maxDcCount, dcCount);
        maxEcCount = Math.max(maxEcCount, ecCount);

        dcdata[r] = new Array(dcCount);

        for (var i = 0; i < dcdata[r].length; i += 1) {
          dcdata[r][i] = 0xff & buffer.getBuffer()[i + offset];
        }
        offset += dcCount;

        var rsPoly = QRUtil.getErrorCorrectPolynomial(ecCount);
        var rawPoly = qrPolynomial(dcdata[r], rsPoly.getLength() - 1);

        var modPoly = rawPoly.mod(rsPoly);
        ecdata[r] = new Array(rsPoly.getLength() - 1);
        for (var i = 0; i < ecdata[r].length; i += 1) {
          var modIndex = i + modPoly.getLength() - ecdata[r].length;
          ecdata[r][i] = (modIndex >= 0)? modPoly.getAt(modIndex) : 0;
        }
      }

      var totalCodeCount = 0;
      for (var i = 0; i < rsBlocks.length; i += 1) {
        totalCodeCount += rsBlocks[i].totalCount;
      }

      var data = new Array(totalCodeCount);
      var index = 0;

      for (var i = 0; i < maxDcCount; i += 1) {
        for (var r = 0; r < rsBlocks.length; r += 1) {
          if (i < dcdata[r].length) {
            data[index] = dcdata[r][i];
            index += 1;
          }
        }
      }

      for (var i = 0; i < maxEcCount; i += 1) {
        for (var r = 0; r < rsBlocks.length; r += 1) {
          if (i < ecdata[r].length) {
            data[index] = ecdata[r][i];
            index += 1;
          }
        }
      }

      return data;
    };

    var createData = function(typeNumber, errorCorrectionLevel, dataList) {

      var rsBlocks = QRRSBlock.getRSBlocks(typeNumber, errorCorrectionLevel);

      var buffer = qrBitBuffer();

      for (var i = 0; i < dataList.length; i += 1) {
        var data = dataList[i];
        buffer.put(data.getMode(), 4);
        buffer.put(data.getLength(), QRUtil.getLengthInBits(data.getMode(), typeNumber) );
        data.write(buffer);
      }

      // calc num max data.
      var totalDataCount = 0;
      for (var i = 0; i < rsBlocks.length; i += 1) {
        totalDataCount += rsBlocks[i].dataCount;
      }

      if (buffer.getLengthInBits() > totalDataCount * 8) {
        throw 'code length overflow. ('
          + buffer.getLengthInBits()
          + '>'
          + totalDataCount * 8
          + ')';
      }

      // end code
      if (buffer.getLengthInBits() + 4 <= totalDataCount * 8) {
        buffer.put(0, 4);
      }

      // padding
      while (buffer.getLengthInBits() % 8 != 0) {
        buffer.putBit(false);
      }

      // padding
      while (true) {

        if (buffer.getLengthInBits() >= totalDataCount * 8) {
          break;
        }
        buffer.put(PAD0, 8);

        if (buffer.getLengthInBits() >= totalDataCount * 8) {
          break;
        }
        buffer.put(PAD1, 8);
      }

      return createBytes(buffer, rsBlocks);
    };

    _this.addData = function(data, mode) {

      mode = mode || 'Byte';

      var newData = null;

      switch(mode) {
      case 'Numeric' :
        newData = qrNumber(data);
        break;
      case 'Alphanumeric' :
        newData = qrAlphaNum(data);
        break;
      case 'Byte' :
        newData = qr8BitByte(data);
        break;
      case 'Kanji' :
        newData = qrKanji(data);
        break;
      default :
        throw 'mode:' + mode;
      }

      _dataList.push(newData);
      _dataCache = null;
    };

    _this.isDark = function(row, col) {
      if (row < 0 || _moduleCount <= row || col < 0 || _moduleCount <= col) {
        throw row + ',' + col;
      }
      return _modules[row][col];
    };

    _this.getModuleCount = function() {
      return _moduleCount;
    };

    _this.make = function() {
      if (_typeNumber < 1) {
        var typeNumber = 1;

        for (; typeNumber < 40; typeNumber++) {
          var rsBlocks = QRRSBlock.getRSBlocks(typeNumber, _errorCorrectionLevel);
          var buffer = qrBitBuffer();

          for (var i = 0; i < _dataList.length; i++) {
            var data = _dataList[i];
            buffer.put(data.getMode(), 4);
            buffer.put(data.getLength(), QRUtil.getLengthInBits(data.getMode(), typeNumber) );
            data.write(buffer);
          }

          var totalDataCount = 0;
          for (var i = 0; i < rsBlocks.length; i++) {
            totalDataCount += rsBlocks[i].dataCount;
          }

          if (buffer.getLengthInBits() <= totalDataCount * 8) {
            break;
          }
        }

        _typeNumber = typeNumber;
      }

      makeImpl(false, getBestMaskPattern() );
    };

    _this.createTableTag = function(cellSize, margin) {

      cellSize = cellSize || 2;
      margin = (typeof margin == 'undefined')? cellSize * 4 : margin;

      var qrHtml = '';

      qrHtml += '<table style="';
      qrHtml += ' border-width: 0px; border-style: none;';
      qrHtml += ' border-collapse: collapse;';
      qrHtml += ' padding: 0px; margin: ' + margin + 'px;';
      qrHtml += '">';
      qrHtml += '<tbody>';

      for (var r = 0; r < _this.getModuleCount(); r += 1) {

        qrHtml += '<tr>';

        for (var c = 0; c < _this.getModuleCount(); c += 1) {
          qrHtml += '<td style="';
          qrHtml += ' border-width: 0px; border-style: none;';
          qrHtml += ' border-collapse: collapse;';
          qrHtml += ' padding: 0px; margin: 0px;';
          qrHtml += ' width: ' + cellSize + 'px;';
          qrHtml += ' height: ' + cellSize + 'px;';
          qrHtml += ' background-color: ';
          qrHtml += _this.isDark(r, c)? '#000000' : '#ffffff';
          qrHtml += ';';
          qrHtml += '"/>';
        }

        qrHtml += '</tr>';
      }

      qrHtml += '</tbody>';
      qrHtml += '</table>';

      return qrHtml;
    };

    _this.createSvgTag = function(cellSize, margin, alt, title) {

      var opts = {};
      if (typeof arguments[0] == 'object') {
        // Called by options.
        opts = arguments[0];
        // overwrite cellSize and margin.
        cellSize = opts.cellSize;
        margin = opts.margin;
        alt = opts.alt;
        title = opts.title;
      }

      cellSize = cellSize || 2;
      margin = (typeof margin == 'undefined')? cellSize * 4 : margin;

      // Compose alt property surrogate
      alt = (typeof alt === 'string') ? {text: alt} : alt || {};
      alt.text = alt.text || null;
      alt.id = (alt.text) ? alt.id || 'qrcode-description' : null;

      // Compose title property surrogate
      title = (typeof title === 'string') ? {text: title} : title || {};
      title.text = title.text || null;
      title.id = (title.text) ? title.id || 'qrcode-title' : null;

      var size = _this.getModuleCount() * cellSize + margin * 2;
      var c, mc, r, mr, qrSvg='', rect;

      rect = 'l' + cellSize + ',0 0,' + cellSize +
        ' -' + cellSize + ',0 0,-' + cellSize + 'z ';

      qrSvg += '<svg version="1.1" xmlns="http://www.w3.org/2000/svg"';
      qrSvg += !opts.scalable ? ' width="' + size + 'px" height="' + size + 'px"' : '';
      qrSvg += ' viewBox="0 0 ' + size + ' ' + size + '" ';
      qrSvg += ' preserveAspectRatio="xMinYMin meet"';
      qrSvg += (title.text || alt.text) ? ' role="img" aria-labelledby="' +
          escapeXml([title.id, alt.id].join(' ').trim() ) + '"' : '';
      qrSvg += '>';
      qrSvg += (title.text) ? '<title id="' + escapeXml(title.id) + '">' +
          escapeXml(title.text) + '</title>' : '';
      qrSvg += (alt.text) ? '<description id="' + escapeXml(alt.id) + '">' +
          escapeXml(alt.text) + '</description>' : '';
      qrSvg += '<rect width="100%" height="100%" fill="white" cx="0" cy="0"/>';
      qrSvg += '<path d="';

      for (r = 0; r < _this.getModuleCount(); r += 1) {
        mr = r * cellSize + margin;
        for (c = 0; c < _this.getModuleCount(); c += 1) {
          if (_this.isDark(r, c) ) {
            mc = c*cellSize+margin;
            qrSvg += 'M' + mc + ',' + mr + rect;
          }
        }
      }

      qrSvg += '" stroke="transparent" fill="black"/>';
      qrSvg += '</svg>';

      return qrSvg;
    };

    _this.createDataURL = function(cellSize, margin) {

      cellSize = cellSize || 2;
      margin = (typeof margin == 'undefined')? cellSize * 4 : margin;

      var size = _this.getModuleCount() * cellSize + margin * 2;
      var min = margin;
      var max = size - margin;

      return createDataURL(size, size, function(x, y) {
        if (min <= x && x < max && min <= y && y < max) {
          var c = Math.floor( (x - min) / cellSize);
          var r = Math.floor( (y - min) / cellSize);
          return _this.isDark(r, c)? 0 : 1;
        } else {
          return 1;
        }
      } );
    };

    _this.createImgTag = function(cellSize, margin, alt) {

      cellSize = cellSize || 2;
      margin = (typeof margin == 'undefined')? cellSize * 4 : margin;

      var size = _this.getModuleCount() * cellSize + margin * 2;

      var img = '';
      img += '<img';
      img += '\u0020src="';
      img += _this.createDataURL(cellSize, margin);
      img += '"';
      img += '\u0020width="';
      img += size;
      img += '"';
      img += '\u0020height="';
      img += size;
      img += '"';
      if (alt) {
        img += '\u0020alt="';
        img += escapeXml(alt);
        img += '"';
      }
      img += '/>';

      return img;
    };

    var escapeXml = function(s) {
      var escaped = '';
      for (var i = 0; i < s.length; i += 1) {
        var c = s.charAt(i);
        switch(c) {
        case '<': escaped += '&lt;'; break;
        case '>': escaped += '&gt;'; break;
        case '&': escaped += '&amp;'; break;
        case '"': escaped += '&quot;'; break;
        default : escaped += c; break;
        }
      }
      return escaped;
    };

    var _createHalfASCII = function(margin) {
      var cellSize = 1;
      margin = (typeof margin == 'undefined')? cellSize * 2 : margin;

      var size = _this.getModuleCount() * cellSize + margin * 2;
      var min = margin;
      var max = size - margin;

      var y, x, r1, r2, p;

      var blocks = {
        '██': '█',
        '█ ': '▀',
        ' █': '▄',
        '  ': ' '
      };

      var blocksLastLineNoMargin = {
        '██': '▀',
        '█ ': '▀',
        ' █': ' ',
        '  ': ' '
      };

      var ascii = '';
      for (y = 0; y < size; y += 2) {
        r1 = Math.floor((y - min) / cellSize);
        r2 = Math.floor((y + 1 - min) / cellSize);
        for (x = 0; x < size; x += 1) {
          p = '█';

          if (min <= x && x < max && min <= y && y < max && _this.isDark(r1, Math.floor((x - min) / cellSize))) {
            p = ' ';
          }

          if (min <= x && x < max && min <= y+1 && y+1 < max && _this.isDark(r2, Math.floor((x - min) / cellSize))) {
            p += ' ';
          }
          else {
            p += '█';
          }

          // Output 2 characters per pixel, to create full square. 1 character per pixels gives only half width of square.
          ascii += (margin < 1 && y+1 >= max) ? blocksLastLineNoMargin[p] : blocks[p];
        }

        ascii += '\n';
      }

      if (size % 2 && margin > 0) {
        return ascii.substring(0, ascii.length - size - 1) + Array(size+1).join('▀');
      }

      return ascii.substring(0, ascii.length-1);
    };

    _this.createASCII = function(cellSize, margin) {
      cellSize = cellSize || 1;

      if (cellSize < 2) {
        return _createHalfASCII(margin);
      }

      cellSize -= 1;
      margin = (typeof margin == 'undefined')? cellSize * 2 : margin;

      var size = _this.getModuleCount() * cellSize + margin * 2;
      var min = margin;
      var max = size - margin;

      var y, x, r, p;

      var white = Array(cellSize+1).join('██');
      var black = Array(cellSize+1).join('  ');

      var ascii = '';
      var line = '';
      for (y = 0; y < size; y += 1) {
        r = Math.floor( (y - min) / cellSize);
        line = '';
        for (x = 0; x < size; x += 1) {
          p = 1;

          if (min <= x && x < max && min <= y && y < max && _this.isDark(r, Math.floor((x - min) / cellSize))) {
            p = 0;
          }

          // Output 2 characters per pixel, to create full square. 1 character per pixels gives only half width of square.
          line += p ? white : black;
        }

        for (r = 0; r < cellSize; r += 1) {
          ascii += line + '\n';
        }
      }

      return ascii.substring(0, ascii.length-1);
    };

    _this.renderTo2dContext = function(context, cellSize) {
      cellSize = cellSize || 2;
      var length = _this.getModuleCount();
      for (var row = 0; row < length; row++) {
        for (var col = 0; col < length; col++) {
          context.fillStyle = _this.isDark(row, col) ? 'black' : 'white';
          context.fillRect(row * cellSize, col * cellSize, cellSize, cellSize);
        }
      }
    }

    return _this;
  };

  //---------------------------------------------------------------------
  // qrcode.stringToBytes
  //---------------------------------------------------------------------

  qrcode.stringToBytesFuncs = {
    'default' : function(s) {
      var bytes = [];
      for (var i = 0; i < s.length; i += 1) {
        var c = s.charCodeAt(i);
        bytes.push(c & 0xff);
      }
      return bytes;
    }
  };

  qrcode.stringToBytes = qrcode.stringToBytesFuncs['default'];

  //---------------------------------------------------------------------
  // qrcode.createStringToBytes
  //---------------------------------------------------------------------

  /**
   * @param unicodeData base64 string of byte array.
   * [16bit Unicode],[16bit Bytes], ...
   * @param numChars
   */
  qrcode.createStringToBytes = function(unicodeData, numChars) {

    // create conversion map.

    var unicodeMap = function() {

      var bin = base64DecodeInputStream(unicodeData);
      var read = function() {
        var b = bin.read();
        if (b == -1) throw 'eof';
        return b;
      };

      var count = 0;
      var unicodeMap = {};
      while (true) {
        var b0 = bin.read();
        if (b0 == -1) break;
        var b1 = read();
        var b2 = read();
        var b3 = read();
        var k = String.fromCharCode( (b0 << 8) | b1);
        var v = (b2 << 8) | b3;
        unicodeMap[k] = v;
        count += 1;
      }
      if (count != numChars) {
        throw count + ' != ' + numChars;
      }

      return unicodeMap;
    }();

    var unknownChar = '?'.charCodeAt(0);

    return function(s) {
      var bytes = [];
      for (var i = 0; i < s.length; i += 1) {
        var c = s.charCodeAt(i);
        if (c < 128) {
          bytes.push(c);
        } else {
          var b = unicodeMap[s.charAt(i)];
          if (typeof b == 'number') {
            if ( (b & 0xff) == b) {
              // 1byte
              bytes.push(b);
            } else {
              // 2bytes
              bytes.push(b >>> 8);
              bytes.push(b & 0xff);
            }
          } else {
            bytes.push(unknownChar);
          }
        }
      }
      return bytes;
    };
  };

  //---------------------------------------------------------------------
  // QRMode
  //---------------------------------------------------------------------

  var QRMode = {
    MODE_NUMBER :    1 << 0,
    MODE_ALPHA_NUM : 1 << 1,
    MODE_8BIT_BYTE : 1 << 2,
    MODE_KANJI :     1 << 3
  };

  //---------------------------------------------------------------------
  // QRErrorCorrectionLevel
  //---------------------------------------------------------------------

  var QRErrorCorrectionLevel = {
    L : 1,
    M : 0,
    Q : 3,
    H : 2
  };

  //---------------------------------------------------------------------
  // QRMaskPattern
  //---------------------------------------------------------------------

  var QRMaskPattern = {
    PATTERN000 : 0,
    PATTERN001 : 1,
    PATTERN010 : 2,
    PATTERN011 : 3,
    PATTERN100 : 4,
    PATTERN101 : 5,
    PATTERN110 : 6,
    PATTERN111 : 7
  };

  //---------------------------------------------------------------------
  // QRUtil
  //---------------------------------------------------------------------

  var QRUtil = function() {

    var PATTERN_POSITION_TABLE = [
      [],
      [6, 18],
      [6, 22],
      [6, 26],
      [6, 30],
      [6, 34],
      [6, 22, 38],
      [6, 24, 42],
      [6, 26, 46],
      [6, 28, 50],
      [6, 30, 54],
      [6, 32, 58],
      [6, 34, 62],
      [6, 26, 46, 66],
      [6, 26, 48, 70],
      [6, 26, 50, 74],
      [6, 30, 54, 78],
      [6, 30, 56, 82],
      [6, 30, 58, 86],
      [6, 34, 62, 90],
      [6, 28, 50, 72, 94],
      [6, 26, 50, 74, 98],
      [6, 30, 54, 78, 102],
      [6, 28, 54, 80, 106],
      [6, 32, 58, 84, 110],
      [6, 30, 58, 86, 114],
      [6, 34, 62, 90, 118],
      [6, 26, 50, 74, 98, 122],
      [6, 30, 54, 78, 102, 126],
      [6, 26, 52, 78, 104, 130],
      [6, 30, 56, 82, 108, 134],
      [6, 34, 60, 86, 112, 138],
      [6, 30, 58, 86, 114, 142],
      [6, 34, 62, 90, 118, 146],
      [6, 30, 54, 78, 102, 126, 150],
      [6, 24, 50, 76, 102, 128, 154],
      [6, 28, 54, 80, 106, 132, 158],
      [6, 32, 58, 84, 110, 136, 162],
      [6, 26, 54, 82, 110, 138, 166],
      [6, 30, 58, 86, 114, 142, 170]
    ];
    var G15 = (1 << 10) | (1 << 8) | (1 << 5) | (1 << 4) | (1 << 2) | (1 << 1) | (1 << 0);
    var G18 = (1 << 12) | (1 << 11) | (1 << 10) | (1 << 9) | (1 << 8) | (1 << 5) | (1 << 2) | (1 << 0);
    var G15_MASK = (1 << 14) | (1 << 12) | (1 << 10) | (1 << 4) | (1 << 1);

    var _this = {};

    var getBCHDigit = function(data) {
      var digit = 0;
      while (data != 0) {
        digit += 1;
        data >>>= 1;
      }
      return digit;
    };

    _this.getBCHTypeInfo = function(data) {
      var d = data << 10;
      while (getBCHDigit(d) - getBCHDigit(G15) >= 0) {
        d ^= (G15 << (getBCHDigit(d) - getBCHDigit(G15) ) );
      }
      return ( (data << 10) | d) ^ G15_MASK;
    };

    _this.getBCHTypeNumber = function(data) {
      var d = data << 12;
      while (getBCHDigit(d) - getBCHDigit(G18) >= 0) {
        d ^= (G18 << (getBCHDigit(d) - getBCHDigit(G18) ) );
      }
      return (data << 12) | d;
    };

    _this.getPatternPosition = function(typeNumber) {
      return PATTERN_POSITION_TABLE[typeNumber - 1];
    };

    _this.getMaskFunction = function(maskPattern) {

      switch (maskPattern) {

      case QRMaskPattern.PATTERN000 :
        return function(i, j) { return (i + j) % 2 == 0; };
      case QRMaskPattern.PATTERN001 :
        return function(i, j) { return i % 2 == 0; };
      case QRMaskPattern.PATTERN010 :
        return function(i, j) { return j % 3 == 0; };
      case QRMaskPattern.PATTERN011 :
        return function(i, j) { return (i + j) % 3 == 0; };
      case QRMaskPattern.PATTERN100 :
        return function(i, j) { return (Math.floor(i / 2) + Math.floor(j / 3) ) % 2 == 0; };
      case QRMaskPattern.PATTERN101 :
        return function(i, j) { return (i * j) % 2 + (i * j) % 3 == 0; };
      case QRMaskPattern.PATTERN110 :
        return function(i, j) { return ( (i * j) % 2 + (i * j) % 3) % 2 == 0; };
      case QRMaskPattern.PATTERN111 :
        return function(i, j) { return ( (i * j) % 3 + (i + j) % 2) % 2 == 0; };

      default :
        throw 'bad maskPattern:' + maskPattern;
      }
    };

    _this.getErrorCorrectPolynomial = function(errorCorrectLength) {
      var a = qrPolynomial([1], 0);
      for (var i = 0; i < errorCorrectLength; i += 1) {
        a = a.multiply(qrPolynomial([1, QRMath.gexp(i)], 0) );
      }
      return a;
    };

    _this.getLengthInBits = function(mode, type) {

      if (1 <= type && type < 10) {

        // 1 - 9

        switch(mode) {
        case QRMode.MODE_NUMBER    : return 10;
        case QRMode.MODE_ALPHA_NUM : return 9;
        case QRMode.MODE_8BIT_BYTE : return 8;
        case QRMode.MODE_KANJI     : return 8;
        default :
          throw 'mode:' + mode;
        }

      } else if (type < 27) {

        // 10 - 26

        switch(mode) {
        case QRMode.MODE_NUMBER    : return 12;
        case QRMode.MODE_ALPHA_NUM : return 11;
        case QRMode.MODE_8BIT_BYTE : return 16;
        case QRMode.MODE_KANJI     : return 10;
        default :
          throw 'mode:' + mode;
        }

      } else if (type < 41) {

        // 27 - 40

        switch(mode) {
        case QRMode.MODE_NUMBER    : return 14;
        case QRMode.MODE_ALPHA_NUM : return 13;
        case QRMode.MODE_8BIT_BYTE : return 16;
        case QRMode.MODE_KANJI     : return 12;
        default :
          throw 'mode:' + mode;
        }

      } else {
        throw 'type:' + type;
      }
    };

    _this.getLostPoint = function(qrcode) {

      var moduleCount = qrcode.getModuleCount();

      var lostPoint = 0;

      // LEVEL1

      for (var row = 0; row < moduleCount; row += 1) {
        for (var col = 0; col < moduleCount; col += 1) {

          var sameCount = 0;
          var dark = qrcode.isDark(row, col);

          for (var r = -1; r <= 1; r += 1) {

            if (row + r < 0 || moduleCount <= row + r) {
              continue;
            }

            for (var c = -1; c <= 1; c += 1) {

              if (col + c < 0 || moduleCount <= col + c) {
                continue;
              }

              if (r == 0 && c == 0) {
                continue;
              }

              if (dark == qrcode.isDark(row + r, col + c) ) {
                sameCount += 1;
              }
            }
          }

          if (sameCount > 5) {
            lostPoint += (3 + sameCount - 5);
          }
        }
      };

      // LEVEL2

      for (var row = 0; row < moduleCount - 1; row += 1) {
        for (var col = 0; col < moduleCount - 1; col += 1) {
          var count = 0;
          if (qrcode.isDark(row, col) ) count += 1;
          if (qrcode.isDark(row + 1, col) ) count += 1;
          if (qrcode.isDark(row, col + 1) ) count += 1;
          if (qrcode.isDark(row + 1, col + 1) ) count += 1;
          if (count == 0 || count == 4) {
            lostPoint += 3;
          }
        }
      }

      // LEVEL3

      for (var row = 0; row < moduleCount; row += 1) {
        for (var col = 0; col < moduleCount - 6; col += 1) {
          if (qrcode.isDark(row, col)
              && !qrcode.isDark(row, col + 1)
              &&  qrcode.isDark(row, col + 2)
              &&  qrcode.isDark(row, col + 3)
              &&  qrcode.isDark(row, col + 4)
              && !qrcode.isDark(row, col + 5)
              &&  qrcode.isDark(row, col + 6) ) {
            lostPoint += 40;
          }
        }
      }

      for (var col = 0; col < moduleCount; col += 1) {
        for (var row = 0; row < moduleCount - 6; row += 1) {
          if (qrcode.isDark(row, col)
              && !qrcode.isDark(row + 1, col)
              &&  qrcode.isDark(row + 2, col)
              &&  qrcode.isDark(row + 3, col)
              &&  qrcode.isDark(row + 4, col)
              && !qrcode.isDark(row + 5, col)
              &&  qrcode.isDark(row + 6, col) ) {
            lostPoint += 40;
          }
        }
      }

      // LEVEL4

      var darkCount = 0;

      for (var col = 0; col < moduleCount; col += 1) {
        for (var row = 0; row < moduleCount; row += 1) {
          if (qrcode.isDark(row, col) ) {
            darkCount += 1;
          }
        }
      }

      var ratio = Math.abs(100 * darkCount / moduleCount / moduleCount - 50) / 5;
      lostPoint += ratio * 10;

      return lostPoint;
    };

    return _this;
  }();

  //---------------------------------------------------------------------
  // QRMath
  //---------------------------------------------------------------------

  var QRMath = function() {

    var EXP_TABLE = new Array(256);
    var LOG_TABLE = new Array(256);

    // initialize tables
    for (var i = 0; i < 8; i += 1) {
      EXP_TABLE[i] = 1 << i;
    }
    for (var i = 8; i < 256; i += 1) {
      EXP_TABLE[i] = EXP_TABLE[i - 4]
        ^ EXP_TABLE[i - 5]
        ^ EXP_TABLE[i - 6]
        ^ EXP_TABLE[i - 8];
    }
    for (var i = 0; i < 255; i += 1) {
      LOG_TABLE[EXP_TABLE[i] ] = i;
    }

    var _this = {};

    _this.glog = function(n) {

      if (n < 1) {
        throw 'glog(' + n + ')';
      }

      return LOG_TABLE[n];
    };

    _this.gexp = function(n) {

      while (n < 0) {
        n += 255;
      }

      while (n >= 256) {
        n -= 255;
      }

      return EXP_TABLE[n];
    };

    return _this;
  }();

  //---------------------------------------------------------------------
  // qrPolynomial
  //---------------------------------------------------------------------

  function qrPolynomial(num, shift) {

    if (typeof num.length == 'undefined') {
      throw num.length + '/' + shift;
    }

    var _num = function() {
      var offset = 0;
      while (offset < num.length && num[offset] == 0) {
        offset += 1;
      }
      var _num = new Array(num.length - offset + shift);
      for (var i = 0; i < num.length - offset; i += 1) {
        _num[i] = num[i + offset];
      }
      return _num;
    }();

    var _this = {};

    _this.getAt = function(index) {
      return _num[index];
    };

    _this.getLength = function() {
      return _num.length;
    };

    _this.multiply = function(e) {

      var num = new Array(_this.getLength() + e.getLength() - 1);

      for (var i = 0; i < _this.getLength(); i += 1) {
        for (var j = 0; j < e.getLength(); j += 1) {
          num[i + j] ^= QRMath.gexp(QRMath.glog(_this.getAt(i) ) + QRMath.glog(e.getAt(j) ) );
        }
      }

      return qrPolynomial(num, 0);
    };

    _this.mod = function(e) {

      if (_this.getLength() - e.getLength() < 0) {
        return _this;
      }

      var ratio = QRMath.glog(_this.getAt(0) ) - QRMath.glog(e.getAt(0) );

      var num = new Array(_this.getLength() );
      for (var i = 0; i < _this.getLength(); i += 1) {
        num[i] = _this.getAt(i);
      }

      for (var i = 0; i < e.getLength(); i += 1) {
        num[i] ^= QRMath.gexp(QRMath.glog(e.getAt(i) ) + ratio);
      }

      // recursive call
      return qrPolynomial(num, 0).mod(e);
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // QRRSBlock
  //---------------------------------------------------------------------

  var QRRSBlock = function() {

    var RS_BLOCK_TABLE = [

      // L
      // M
      // Q
      // H

      // 1
      [1, 26, 19],
      [1, 26, 16],
      [1, 26, 13],
      [1, 26, 9],

      // 2
      [1, 44, 34],
      [1, 44, 28],
      [1, 44, 22],
      [1, 44, 16],

      // 3
      [1, 70, 55],
      [1, 70, 44],
      [2, 35, 17],
      [2, 35, 13],

      // 4
      [1, 100, 80],
      [2, 50, 32],
      [2, 50, 24],
      [4, 25, 9],

      // 5
      [1, 134, 108],
      [2, 67, 43],
      [2, 33, 15, 2, 34, 16],
      [2, 33, 11, 2, 34, 12],

      // 6
      [2, 86, 68],
      [4, 43, 27],
      [4, 43, 19],
      [4, 43, 15],

      // 7
      [2, 98, 78],
      [4, 49, 31],
      [2, 32, 14, 4, 33, 15],
      [4, 39, 13, 1, 40, 14],

      // 8
      [2, 121, 97],
      [2, 60, 38, 2, 61, 39],
      [4, 40, 18, 2, 41, 19],
      [4, 40, 14, 2, 41, 15],

      // 9
      [2, 146, 116],
      [3, 58, 36, 2, 59, 37],
      [4, 36, 16, 4, 37, 17],
      [4, 36, 12, 4, 37, 13],

      // 10
      [2, 86, 68, 2, 87, 69],
      [4, 69, 43, 1, 70, 44],
      [6, 43, 19, 2, 44, 20],
      [6, 43, 15, 2, 44, 16],

      // 11
      [4, 101, 81],
      [1, 80, 50, 4, 81, 51],
      [4, 50, 22, 4, 51, 23],
      [3, 36, 12, 8, 37, 13],

      // 12
      [2, 116, 92, 2, 117, 93],
      [6, 58, 36, 2, 59, 37],
      [4, 46, 20, 6, 47, 21],
      [7, 42, 14, 4, 43, 15],

      // 13
      [4, 133, 107],
      [8, 59, 37, 1, 60, 38],
      [8, 44, 20, 4, 45, 21],
      [12, 33, 11, 4, 34, 12],

      // 14
      [3, 145, 115, 1, 146, 116],
      [4, 64, 40, 5, 65, 41],
      [11, 36, 16, 5, 37, 17],
      [11, 36, 12, 5, 37, 13],

      // 15
      [5, 109, 87, 1, 110, 88],
      [5, 65, 41, 5, 66, 42],
      [5, 54, 24, 7, 55, 25],
      [11, 36, 12, 7, 37, 13],

      // 16
      [5, 122, 98, 1, 123, 99],
      [7, 73, 45, 3, 74, 46],
      [15, 43, 19, 2, 44, 20],
      [3, 45, 15, 13, 46, 16],

      // 17
      [1, 135, 107, 5, 136, 108],
      [10, 74, 46, 1, 75, 47],
      [1, 50, 22, 15, 51, 23],
      [2, 42, 14, 17, 43, 15],

      // 18
      [5, 150, 120, 1, 151, 121],
      [9, 69, 43, 4, 70, 44],
      [17, 50, 22, 1, 51, 23],
      [2, 42, 14, 19, 43, 15],

      // 19
      [3, 141, 113, 4, 142, 114],
      [3, 70, 44, 11, 71, 45],
      [17, 47, 21, 4, 48, 22],
      [9, 39, 13, 16, 40, 14],

      // 20
      [3, 135, 107, 5, 136, 108],
      [3, 67, 41, 13, 68, 42],
      [15, 54, 24, 5, 55, 25],
      [15, 43, 15, 10, 44, 16],

      // 21
      [4, 144, 116, 4, 145, 117],
      [17, 68, 42],
      [17, 50, 22, 6, 51, 23],
      [19, 46, 16, 6, 47, 17],

      // 22
      [2, 139, 111, 7, 140, 112],
      [17, 74, 46],
      [7, 54, 24, 16, 55, 25],
      [34, 37, 13],

      // 23
      [4, 151, 121, 5, 152, 122],
      [4, 75, 47, 14, 76, 48],
      [11, 54, 24, 14, 55, 25],
      [16, 45, 15, 14, 46, 16],

      // 24
      [6, 147, 117, 4, 148, 118],
      [6, 73, 45, 14, 74, 46],
      [11, 54, 24, 16, 55, 25],
      [30, 46, 16, 2, 47, 17],

      // 25
      [8, 132, 106, 4, 133, 107],
      [8, 75, 47, 13, 76, 48],
      [7, 54, 24, 22, 55, 25],
      [22, 45, 15, 13, 46, 16],

      // 26
      [10, 142, 114, 2, 143, 115],
      [19, 74, 46, 4, 75, 47],
      [28, 50, 22, 6, 51, 23],
      [33, 46, 16, 4, 47, 17],

      // 27
      [8, 152, 122, 4, 153, 123],
      [22, 73, 45, 3, 74, 46],
      [8, 53, 23, 26, 54, 24],
      [12, 45, 15, 28, 46, 16],

      // 28
      [3, 147, 117, 10, 148, 118],
      [3, 73, 45, 23, 74, 46],
      [4, 54, 24, 31, 55, 25],
      [11, 45, 15, 31, 46, 16],

      // 29
      [7, 146, 116, 7, 147, 117],
      [21, 73, 45, 7, 74, 46],
      [1, 53, 23, 37, 54, 24],
      [19, 45, 15, 26, 46, 16],

      // 30
      [5, 145, 115, 10, 146, 116],
      [19, 75, 47, 10, 76, 48],
      [15, 54, 24, 25, 55, 25],
      [23, 45, 15, 25, 46, 16],

      // 31
      [13, 145, 115, 3, 146, 116],
      [2, 74, 46, 29, 75, 47],
      [42, 54, 24, 1, 55, 25],
      [23, 45, 15, 28, 46, 16],

      // 32
      [17, 145, 115],
      [10, 74, 46, 23, 75, 47],
      [10, 54, 24, 35, 55, 25],
      [19, 45, 15, 35, 46, 16],

      // 33
      [17, 145, 115, 1, 146, 116],
      [14, 74, 46, 21, 75, 47],
      [29, 54, 24, 19, 55, 25],
      [11, 45, 15, 46, 46, 16],

      // 34
      [13, 145, 115, 6, 146, 116],
      [14, 74, 46, 23, 75, 47],
      [44, 54, 24, 7, 55, 25],
      [59, 46, 16, 1, 47, 17],

      // 35
      [12, 151, 121, 7, 152, 122],
      [12, 75, 47, 26, 76, 48],
      [39, 54, 24, 14, 55, 25],
      [22, 45, 15, 41, 46, 16],

      // 36
      [6, 151, 121, 14, 152, 122],
      [6, 75, 47, 34, 76, 48],
      [46, 54, 24, 10, 55, 25],
      [2, 45, 15, 64, 46, 16],

      // 37
      [17, 152, 122, 4, 153, 123],
      [29, 74, 46, 14, 75, 47],
      [49, 54, 24, 10, 55, 25],
      [24, 45, 15, 46, 46, 16],

      // 38
      [4, 152, 122, 18, 153, 123],
      [13, 74, 46, 32, 75, 47],
      [48, 54, 24, 14, 55, 25],
      [42, 45, 15, 32, 46, 16],

      // 39
      [20, 147, 117, 4, 148, 118],
      [40, 75, 47, 7, 76, 48],
      [43, 54, 24, 22, 55, 25],
      [10, 45, 15, 67, 46, 16],

      // 40
      [19, 148, 118, 6, 149, 119],
      [18, 75, 47, 31, 76, 48],
      [34, 54, 24, 34, 55, 25],
      [20, 45, 15, 61, 46, 16]
    ];

    var qrRSBlock = function(totalCount, dataCount) {
      var _this = {};
      _this.totalCount = totalCount;
      _this.dataCount = dataCount;
      return _this;
    };

    var _this = {};

    var getRsBlockTable = function(typeNumber, errorCorrectionLevel) {

      switch(errorCorrectionLevel) {
      case QRErrorCorrectionLevel.L :
        return RS_BLOCK_TABLE[(typeNumber - 1) * 4 + 0];
      case QRErrorCorrectionLevel.M :
        return RS_BLOCK_TABLE[(typeNumber - 1) * 4 + 1];
      case QRErrorCorrectionLevel.Q :
        return RS_BLOCK_TABLE[(typeNumber - 1) * 4 + 2];
      case QRErrorCorrectionLevel.H :
        return RS_BLOCK_TABLE[(typeNumber - 1) * 4 + 3];
      default :
        return undefined;
      }
    };

    _this.getRSBlocks = function(typeNumber, errorCorrectionLevel) {

      var rsBlock = getRsBlockTable(typeNumber, errorCorrectionLevel);

      if (typeof rsBlock == 'undefined') {
        throw 'bad rs block @ typeNumber:' + typeNumber +
            '/errorCorrectionLevel:' + errorCorrectionLevel;
      }

      var length = rsBlock.length / 3;

      var list = [];

      for (var i = 0; i < length; i += 1) {

        var count = rsBlock[i * 3 + 0];
        var totalCount = rsBlock[i * 3 + 1];
        var dataCount = rsBlock[i * 3 + 2];

        for (var j = 0; j < count; j += 1) {
          list.push(qrRSBlock(totalCount, dataCount) );
        }
      }

      return list;
    };

    return _this;
  }();

  //---------------------------------------------------------------------
  // qrBitBuffer
  //---------------------------------------------------------------------

  var qrBitBuffer = function() {

    var _buffer = [];
    var _length = 0;

    var _this = {};

    _this.getBuffer = function() {
      return _buffer;
    };

    _this.getAt = function(index) {
      var bufIndex = Math.floor(index / 8);
      return ( (_buffer[bufIndex] >>> (7 - index % 8) ) & 1) == 1;
    };

    _this.put = function(num, length) {
      for (var i = 0; i < length; i += 1) {
        _this.putBit( ( (num >>> (length - i - 1) ) & 1) == 1);
      }
    };

    _this.getLengthInBits = function() {
      return _length;
    };

    _this.putBit = function(bit) {

      var bufIndex = Math.floor(_length / 8);
      if (_buffer.length <= bufIndex) {
        _buffer.push(0);
      }

      if (bit) {
        _buffer[bufIndex] |= (0x80 >>> (_length % 8) );
      }

      _length += 1;
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // qrNumber
  //---------------------------------------------------------------------

  var qrNumber = function(data) {

    var _mode = QRMode.MODE_NUMBER;
    var _data = data;

    var _this = {};

    _this.getMode = function() {
      return _mode;
    };

    _this.getLength = function(buffer) {
      return _data.length;
    };

    _this.write = function(buffer) {

      var data = _data;

      var i = 0;

      while (i + 2 < data.length) {
        buffer.put(strToNum(data.substring(i, i + 3) ), 10);
        i += 3;
      }

      if (i < data.length) {
        if (data.length - i == 1) {
          buffer.put(strToNum(data.substring(i, i + 1) ), 4);
        } else if (data.length - i == 2) {
          buffer.put(strToNum(data.substring(i, i + 2) ), 7);
        }
      }
    };

    var strToNum = function(s) {
      var num = 0;
      for (var i = 0; i < s.length; i += 1) {
        num = num * 10 + chatToNum(s.charAt(i) );
      }
      return num;
    };

    var chatToNum = function(c) {
      if ('0' <= c && c <= '9') {
        return c.charCodeAt(0) - '0'.charCodeAt(0);
      }
      throw 'illegal char :' + c;
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // qrAlphaNum
  //---------------------------------------------------------------------

  var qrAlphaNum = function(data) {

    var _mode = QRMode.MODE_ALPHA_NUM;
    var _data = data;

    var _this = {};

    _this.getMode = function() {
      return _mode;
    };

    _this.getLength = function(buffer) {
      return _data.length;
    };

    _this.write = function(buffer) {

      var s = _data;

      var i = 0;

      while (i + 1 < s.length) {
        buffer.put(
          getCode(s.charAt(i) ) * 45 +
          getCode(s.charAt(i + 1) ), 11);
        i += 2;
      }

      if (i < s.length) {
        buffer.put(getCode(s.charAt(i) ), 6);
      }
    };

    var getCode = function(c) {

      if ('0' <= c && c <= '9') {
        return c.charCodeAt(0) - '0'.charCodeAt(0);
      } else if ('A' <= c && c <= 'Z') {
        return c.charCodeAt(0) - 'A'.charCodeAt(0) + 10;
      } else {
        switch (c) {
        case ' ' : return 36;
        case '$' : return 37;
        case '%' : return 38;
        case '*' : return 39;
        case '+' : return 40;
        case '-' : return 41;
        case '.' : return 42;
        case '/' : return 43;
        case ':' : return 44;
        default :
          throw 'illegal char :' + c;
        }
      }
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // qr8BitByte
  //---------------------------------------------------------------------

  var qr8BitByte = function(data) {

    var _mode = QRMode.MODE_8BIT_BYTE;
    var _data = data;
    var _bytes = qrcode.stringToBytes(data);

    var _this = {};

    _this.getMode = function() {
      return _mode;
    };

    _this.getLength = function(buffer) {
      return _bytes.length;
    };

    _this.write = function(buffer) {
      for (var i = 0; i < _bytes.length; i += 1) {
        buffer.put(_bytes[i], 8);
      }
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // qrKanji
  //---------------------------------------------------------------------

  var qrKanji = function(data) {

    var _mode = QRMode.MODE_KANJI;
    var _data = data;

    var stringToBytes = qrcode.stringToBytesFuncs['SJIS'];
    if (!stringToBytes) {
      throw 'sjis not supported.';
    }
    !function(c, code) {
      // self test for sjis support.
      var test = stringToBytes(c);
      if (test.length != 2 || ( (test[0] << 8) | test[1]) != code) {
        throw 'sjis not supported.';
      }
    }('\u53cb', 0x9746);

    var _bytes = stringToBytes(data);

    var _this = {};

    _this.getMode = function() {
      return _mode;
    };

    _this.getLength = function(buffer) {
      return ~~(_bytes.length / 2);
    };

    _this.write = function(buffer) {

      var data = _bytes;

      var i = 0;

      while (i + 1 < data.length) {

        var c = ( (0xff & data[i]) << 8) | (0xff & data[i + 1]);

        if (0x8140 <= c && c <= 0x9FFC) {
          c -= 0x8140;
        } else if (0xE040 <= c && c <= 0xEBBF) {
          c -= 0xC140;
        } else {
          throw 'illegal char at ' + (i + 1) + '/' + c;
        }

        c = ( (c >>> 8) & 0xff) * 0xC0 + (c & 0xff);

        buffer.put(c, 13);

        i += 2;
      }

      if (i < data.length) {
        throw 'illegal char at ' + (i + 1);
      }
    };

    return _this;
  };

  //=====================================================================
  // GIF Support etc.
  //

  //---------------------------------------------------------------------
  // byteArrayOutputStream
  //---------------------------------------------------------------------

  var byteArrayOutputStream = function() {

    var _bytes = [];

    var _this = {};

    _this.writeByte = function(b) {
      _bytes.push(b & 0xff);
    };

    _this.writeShort = function(i) {
      _this.writeByte(i);
      _this.writeByte(i >>> 8);
    };

    _this.writeBytes = function(b, off, len) {
      off = off || 0;
      len = len || b.length;
      for (var i = 0; i < len; i += 1) {
        _this.writeByte(b[i + off]);
      }
    };

    _this.writeString = function(s) {
      for (var i = 0; i < s.length; i += 1) {
        _this.writeByte(s.charCodeAt(i) );
      }
    };

    _this.toByteArray = function() {
      return _bytes;
    };

    _this.toString = function() {
      var s = '';
      s += '[';
      for (var i = 0; i < _bytes.length; i += 1) {
        if (i > 0) {
          s += ',';
        }
        s += _bytes[i];
      }
      s += ']';
      return s;
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // base64EncodeOutputStream
  //---------------------------------------------------------------------

  var base64EncodeOutputStream = function() {

    var _buffer = 0;
    var _buflen = 0;
    var _length = 0;
    var _base64 = '';

    var _this = {};

    var writeEncoded = function(b) {
      _base64 += String.fromCharCode(encode(b & 0x3f) );
    };

    var encode = function(n) {
      if (n < 0) {
        // error.
      } else if (n < 26) {
        return 0x41 + n;
      } else if (n < 52) {
        return 0x61 + (n - 26);
      } else if (n < 62) {
        return 0x30 + (n - 52);
      } else if (n == 62) {
        return 0x2b;
      } else if (n == 63) {
        return 0x2f;
      }
      throw 'n:' + n;
    };

    _this.writeByte = function(n) {

      _buffer = (_buffer << 8) | (n & 0xff);
      _buflen += 8;
      _length += 1;

      while (_buflen >= 6) {
        writeEncoded(_buffer >>> (_buflen - 6) );
        _buflen -= 6;
      }
    };

    _this.flush = function() {

      if (_buflen > 0) {
        writeEncoded(_buffer << (6 - _buflen) );
        _buffer = 0;
        _buflen = 0;
      }

      if (_length % 3 != 0) {
        // padding
        var padlen = 3 - _length % 3;
        for (var i = 0; i < padlen; i += 1) {
          _base64 += '=';
        }
      }
    };

    _this.toString = function() {
      return _base64;
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // base64DecodeInputStream
  //---------------------------------------------------------------------

  var base64DecodeInputStream = function(str) {

    var _str = str;
    var _pos = 0;
    var _buffer = 0;
    var _buflen = 0;

    var _this = {};

    _this.read = function() {

      while (_buflen < 8) {

        if (_pos >= _str.length) {
          if (_buflen == 0) {
            return -1;
          }
          throw 'unexpected end of file./' + _buflen;
        }

        var c = _str.charAt(_pos);
        _pos += 1;

        if (c == '=') {
          _buflen = 0;
          return -1;
        } else if (c.match(/^\s$/) ) {
          // ignore if whitespace.
          continue;
        }

        _buffer = (_buffer << 6) | decode(c.charCodeAt(0) );
        _buflen += 6;
      }

      var n = (_buffer >>> (_buflen - 8) ) & 0xff;
      _buflen -= 8;
      return n;
    };

    var decode = function(c) {
      if (0x41 <= c && c <= 0x5a) {
        return c - 0x41;
      } else if (0x61 <= c && c <= 0x7a) {
        return c - 0x61 + 26;
      } else if (0x30 <= c && c <= 0x39) {
        return c - 0x30 + 52;
      } else if (c == 0x2b) {
        return 62;
      } else if (c == 0x2f) {
        return 63;
      } else {
        throw 'c:' + c;
      }
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // gifImage (B/W)
  //---------------------------------------------------------------------

  var gifImage = function(width, height) {

    var _width = width;
    var _height = height;
    var _data = new Array(width * height);

    var _this = {};

    _this.setPixel = function(x, y, pixel) {
      _data[y * _width + x] = pixel;
    };

    _this.write = function(out) {

      //---------------------------------
      // GIF Signature

      out.writeString('GIF87a');

      //---------------------------------
      // Screen Descriptor

      out.writeShort(_width);
      out.writeShort(_height);

      out.writeByte(0x80); // 2bit
      out.writeByte(0);
      out.writeByte(0);

      //---------------------------------
      // Global Color Map

      // black
      out.writeByte(0x00);
      out.writeByte(0x00);
      out.writeByte(0x00);

      // white
      out.writeByte(0xff);
      out.writeByte(0xff);
      out.writeByte(0xff);

      //---------------------------------
      // Image Descriptor

      out.writeString(',');
      out.writeShort(0);
      out.writeShort(0);
      out.writeShort(_width);
      out.writeShort(_height);
      out.writeByte(0);

      //---------------------------------
      // Local Color Map

      //---------------------------------
      // Raster Data

      var lzwMinCodeSize = 2;
      var raster = getLZWRaster(lzwMinCodeSize);

      out.writeByte(lzwMinCodeSize);

      var offset = 0;

      while (raster.length - offset > 255) {
        out.writeByte(255);
        out.writeBytes(raster, offset, 255);
        offset += 255;
      }

      out.writeByte(raster.length - offset);
      out.writeBytes(raster, offset, raster.length - offset);
      out.writeByte(0x00);

      //---------------------------------
      // GIF Terminator
      out.writeString(';');
    };

    var bitOutputStream = function(out) {

      var _out = out;
      var _bitLength = 0;
      var _bitBuffer = 0;

      var _this = {};

      _this.write = function(data, length) {

        if ( (data >>> length) != 0) {
          throw 'length over';
        }

        while (_bitLength + length >= 8) {
          _out.writeByte(0xff & ( (data << _bitLength) | _bitBuffer) );
          length -= (8 - _bitLength);
          data >>>= (8 - _bitLength);
          _bitBuffer = 0;
          _bitLength = 0;
        }

        _bitBuffer = (data << _bitLength) | _bitBuffer;
        _bitLength = _bitLength + length;
      };

      _this.flush = function() {
        if (_bitLength > 0) {
          _out.writeByte(_bitBuffer);
        }
      };

      return _this;
    };

    var getLZWRaster = function(lzwMinCodeSize) {

      var clearCode = 1 << lzwMinCodeSize;
      var endCode = (1 << lzwMinCodeSize) + 1;
      var bitLength = lzwMinCodeSize + 1;

      // Setup LZWTable
      var table = lzwTable();

      for (var i = 0; i < clearCode; i += 1) {
        table.add(String.fromCharCode(i) );
      }
      table.add(String.fromCharCode(clearCode) );
      table.add(String.fromCharCode(endCode) );

      var byteOut = byteArrayOutputStream();
      var bitOut = bitOutputStream(byteOut);

      // clear code
      bitOut.write(clearCode, bitLength);

      var dataIndex = 0;

      var s = String.fromCharCode(_data[dataIndex]);
      dataIndex += 1;

      while (dataIndex < _data.length) {

        var c = String.fromCharCode(_data[dataIndex]);
        dataIndex += 1;

        if (table.contains(s + c) ) {

          s = s + c;

        } else {

          bitOut.write(table.indexOf(s), bitLength);

          if (table.size() < 0xfff) {

            if (table.size() == (1 << bitLength) ) {
              bitLength += 1;
            }

            table.add(s + c);
          }

          s = c;
        }
      }

      bitOut.write(table.indexOf(s), bitLength);

      // end code
      bitOut.write(endCode, bitLength);

      bitOut.flush();

      return byteOut.toByteArray();
    };

    var lzwTable = function() {

      var _map = {};
      var _size = 0;

      var _this = {};

      _this.add = function(key) {
        if (_this.contains(key) ) {
          throw 'dup key:' + key;
        }
        _map[key] = _size;
        _size += 1;
      };

      _this.size = function() {
        return _size;
      };

      _this.indexOf = function(key) {
        return _map[key];
      };

      _this.contains = function(key) {
        return typeof _map[key] != 'undefined';
      };

      return _this;
    };

    return _this;
  };

  var createDataURL = function(width, height, getPixel) {
    var gif = gifImage(width, height);
    for (var y = 0; y < height; y += 1) {
      for (var x = 0; x < width; x += 1) {
        gif.setPixel(x, y, getPixel(x, y) );
      }
    }

    var b = byteArrayOutputStream();
    gif.write(b);

    var base64 = base64EncodeOutputStream();
    var bytes = b.toByteArray();
    for (var i = 0; i < bytes.length; i += 1) {
      base64.writeByte(bytes[i]);
    }
    base64.flush();

    return 'data:image/gif;base64,' + base64;
  };

  //---------------------------------------------------------------------
  // returns qrcode function.

  return qrcode;
}();

// multibyte support
!function() {

  qrcode.stringToBytesFuncs['UTF-8'] = function(s) {
    // http://stackoverflow.com/questions/18729405/how-to-convert-utf8-string-to-byte-array
    function toUTF8Array(str) {
      var utf8 = [];
      for (var i=0; i < str.length; i++) {
        var charcode = str.charCodeAt(i);
        if (charcode < 0x80) utf8.push(charcode);
        else if (charcode < 0x800) {
          utf8.push(0xc0 | (charcode >> 6),
              0x80 | (charcode & 0x3f));
        }
        else if (charcode < 0xd800 || charcode >= 0xe000) {
          utf8.push(0xe0 | (charcode >> 12),
              0x80 | ((charcode>>6) & 0x3f),
              0x80 | (charcode & 0x3f));
        }
        // surrogate pair
        else {
          i++;
          // UTF-16 encodes 0x10000-0x10FFFF by
          // subtracting 0x10000 and splitting the
          // 20 bits of 0x0-0xFFFFF into two halves
          charcode = 0x10000 + (((charcode & 0x3ff)<<10)
            | (str.charCodeAt(i) & 0x3ff));
          utf8.push(0xf0 | (charcode >>18),
              0x80 | ((charcode>>12) & 0x3f),
              0x80 | ((charcode>>6) & 0x3f),
              0x80 | (charcode & 0x3f));
        }
      }
      return utf8;
    }
    return toUTF8Array(s);
  };

}();

(function (factory) {
  if (typeof define === 'function' && define.amd) {
      define([], factory);
  } else if (typeof exports === 'object') {
      module.exports = factory();
  }
}(function () {
    return qrcode;
}));
</script><script>
const $=i=>document.getElementById(i);
function el(tag,cls,...kids){const e=document.createElement(tag);if(cls)e.className=cls;e.append(...kids.filter(k=>k!=null&&k!==''));return e}
async function post(u,b){const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});const d=await r.json();if(!r.ok)throw Error(d.error||'Errore');return d}
// Marchio: la stessa pallina matta della tombola, con il cappello da laureato e gli occhi "? !"
const LOGO=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 124" aria-hidden="true"><g stroke="#0c1230" stroke-width="3.5" stroke-linejoin="round" stroke-linecap="round"><circle cx="60" cy="80" r="40" fill="#ffc82e"/><path d="M30 46V58Q60 42 90 58V46Z" fill="#8b3fd9"/><path d="M60 8L114 30L60 52L6 30Z" fill="#8b3fd9"/><path d="M60 30Q90 32 104 40V60" fill="none"/><circle cx="104" cy="64" r="6" fill="#d8232f"/><circle cx="44" cy="76" r="15" fill="#fff"/><circle cx="77" cy="74" r="12" fill="#fff"/><path d="M34 95Q60 106 88 90Q84 114 60 114Q40 114 34 95Z" fill="#7d0b14"/><path d="M58 113C56 103 74 99 77 108C79 114 76 121 69 121C62 121 59 118 58 113Z" fill="#ff7d8a"/></g><g fill="#0c1230" font-family="Futura,Avenir Next,system-ui,sans-serif" font-weight="700" text-anchor="middle"><text x="44" y="84.500" font-size="24" transform="rotate(-12 44 76)">?</text><text x="77" y="81" font-size="20" transform="rotate(14 77 74)">!</text></g></svg>`;
function brand(cls){const b=el('div','brand '+(cls||'')),w=el('div'),n=el('div','bn'),m=el('span','bm');b.innerHTML=LOGO;[...'Matto'].forEach((x,i)=>{const s=el('span','',x);s.style.transform='rotate('+[-9,7,-6,9,-8][i]+'deg) translateY('+[0,-6,4,-5,3][i]+'%)';m.append(s)});m.setAttribute('aria-hidden','true');n.setAttribute('role','img');n.setAttribute('aria-label','Il Quizzone Matto');n.append(el('span','bt','Il Quizzone '),m);w.append(n,el('div','by','di FrancescoB e Rinox'));b.append(w);return b}
document.querySelectorAll('[data-brand]').forEach(x=>x.replaceWith(brand(x.dataset.brand)));
const num=n=>String(n).replace('-','−').replace(/\B(?=(\d{3})+$)/g,'.'),sgn=n=>(n>0?'+':'')+num(n),anno=(n,u)=>u?num(n)+' '+u:String(n),L='ABCDE',tempo=s=>s.toFixed(2).replace('.',',')+' s';
const awake=()=>{if(!document.hidden&&navigator.wakeLock)navigator.wakeLock.request('screen').catch(()=>{})};document.addEventListener('visibilitychange',awake);document.addEventListener('click',awake,{once:true});awake();
const K='%%KEY%%',WEB=!!'%%WEB%%',TEL='%%MODE%%'==='regia',PIN='%%PIN%%';let chiuso=false,finoA=0,D,fine=0,shown='',prima=null,lineK='',scenaK='';
let avviso='';function errore(t){$('re').textContent=t||'';$('re').hidden=!t;avviso=t||''}
const guasto=x=>x instanceof TypeError?'Connessione assente. Riprova.':x.message;
async function op(o,b){try{errore();return await post('/api/host',{k:K,op:o,step:D&&D.step,...b})}catch(x){errore(guasto(x));return null}}
function qr(box,t){const q=qrcode(0,'M');q.addData(unescape(encodeURIComponent(t)));q.make();box.innerHTML=q.createSvgTag({cellSize:8,margin:24,scalable:true})}
function twice(b,t,f){let k=0;b.textContent=t;b.onclick=()=>{if(k){clearTimeout(k);k=0;b.textContent=t;f()}else{b.textContent='Sicuro? Premi ancora';k=setTimeout(()=>{k=0;b.textContent=t},4000)}}}
// ---- suoni: sintetizzati, nessun file. Suona solo lo schermo grande ----
let AC=null,suono=true;function sblocca(){if(TEL||AC)return;try{AC=new(window.AudioContext||webkitAudioContext)()}catch(e){}}
function nota(f,t,d,tipo='triangle',v=.25){if(!AC||!suono)return;if(AC.state==='suspended')AC.resume();const o=AC.createOscillator(),g=AC.createGain(),a=AC.currentTime+t;o.type=tipo;o.frequency.value=f;g.gain.setValueAtTime(0,a);g.gain.linearRampToValueAtTime(v,a+.01);g.gain.exponentialRampToValueAtTime(.001,a+d);o.connect(g).connect(AC.destination);o.start(a);o.stop(a+d+.05)}
const SU={part:()=>[392,523,659,784].forEach((f,i)=>nota(f,i*.11,.35,'square',.09)),open:()=>{nota(523,0,.2);nota(784,.14,.5)},tic:()=>nota(1000,0,.06,'square',.07),closed:()=>{nota(196,0,.9,'sawtooth',.16);nota(147,.12,1,'sawtooth',.16)},reveal:()=>[523,659,784,1047].forEach((f,i)=>nota(f,i*.08,.6)),buzz:()=>{nota(880,0,.15,'square',.18);nota(660,.13,.4,'square',.18)},ko:()=>{nota(160,0,.5,'sawtooth',.2);nota(120,.25,.7,'sawtooth',.2)},rank:()=>[523,659].forEach((f,i)=>nota(f,i*.12,.4)),finem:()=>[659,587,784].forEach((f,i)=>nota(f,i*.13,.4)),
 end:()=>{for(let i=0;i<34;i++)nota(180+(i%2)*14,i*.12,.12,'triangle',.05+i*.004);[523,523,523,698,880,1047].forEach((f,i)=>nota(f,4.1+[0,.15,.3,.45,.75,1.05][i],i>4?1.6:.4,'square',.13))}};
function lab(){$('snd').textContent=suono?'Suoni accesi':'Suoni spenti'}lab();$('snd').onclick=()=>{suono=!suono;if(!suono)zitta();sblocca();lab()};
// ---- comandi ----
let busy=false;async function next(){if(busy||!D)return;sblocca();if(D.buzz)return;busy=true;await op('next');busy=false}
$('nx').onclick=$('nx2').onclick=next;
$('ro').onclick=()=>{$('reg').hidden=!$('reg').hidden};$('rx').onclick=()=>{$('reg').hidden=true};if(TEL)$('reg').hidden=false;
if(!document.documentElement.requestFullscreen)$('full').hidden=true;$('full').onclick=()=>{sblocca();document.fullscreenElement?document.exitFullscreen():document.documentElement.requestFullscreen()};
document.addEventListener('click',sblocca,{once:true});
document.addEventListener('keydown',e=>{if(e.key==='Escape'){$('qp').hidden=true;if(!TEL)$('reg').hidden=true}if(e.repeat||/INPUT|SELECT|TEXTAREA|SUMMARY/.test(e.target.tagName)||e.metaKey||e.ctrlKey)return;const b=e.target.tagName==='BUTTON';if((e.code==='Space'||e.key==='ArrowRight'||e.key==='PageDown')&&!b){e.preventDefault();next()}if((e.key==='p'||e.key==='P')&&D&&D.cfg.auto)op('pause')});
twice($('vo'),'Annulla la domanda',()=>op('void'));twice($('fi'),'Chiudi questa partita',()=>op('stop'));twice($('fo'),'Dimentica le domande già uscite',()=>op('forget'));
$('nw').onclick=()=>{const b=$('nw'),box=el('div','r'),a=el('button','','Stesse squadre'),c=el('button','','Squadre nuove'),n=el('button','','Lascia stare'),via=()=>box.replaceWith(b);a.onclick=()=>{via();op('new')};c.onclick=()=>{via();op('new',{teams:1})};n.onclick=via;box.style.flex='1 1 100%';box.append(a,c,n);b.replaceWith(box)};
$('ta').onsubmit=async e=>{e.preventDefault();const name=$('tn').value.trim();if(name&&await op('add',{name}))$('tn').value=''};
$('qk').onclick=()=>{$('qp').hidden=true};
$('rp').textContent=WEB?'Apri '+location.origin+'/regia sul tuo telefono e metti la password: hai il pulsante per andare avanti e la risposta giusta sempre sott’occhio.':'Sul telefono apri lo stesso indirizzo delle squadre con /regia in fondo. Ti chiederà questo PIN:';
$('pin').hidden=!PIN;$('pin').onclick=()=>{const b=$('pin');b.textContent=b.textContent===PIN?'Mostra il PIN':PIN};
$('qt0').hidden=WEB;if(!WEB)twice($('qt0'),'Chiudi il programma',async()=>{await op('quit');chiuso=true;$('off').textContent='Programma chiuso. Puoi chiudere questa finestra.';$('off').hidden=false});
$('pz').onclick=$('pz2').onclick=()=>{sblocca();op('pause')};
// ---- voce: legge lo schermo grande ----
let voce=null,tv=0;const scegli=()=>{const v=speechSynthesis.getVoices().filter(v=>/^it/i.test(v.lang));voce=v.find(v=>/enhanced|premium|siri|google/i.test(v.name))||v.find(v=>/alice|federica|luca|emma/i.test(v.name))||v[0]||null};if(self.speechSynthesis){scegli();speechSynthesis.onvoiceschanged=scegli}
function zitta(){clearTimeout(tv);if(self.speechSynthesis)speechSynthesis.cancel()}
function parla(t,tra=0){zitta();if(TEL||!suono||!D.cfg.voice||!self.speechSynthesis||!t)return;tv=setTimeout(()=>{const u=new SpeechSynthesisUtterance(t.replace(/[«»]/g,'').replace(/−/g,'meno '));u.lang='it-IT';if(voce)u.voice=voce;u.rate=1.05;speechSynthesis.speak(u)},tra)}
function racconta(){const A=D.teams.filter(t=>t.att),ph=D.phase,v=A.filter(t=>t.res&&t.res.ok).sort((a,b)=>b.res.d-a.res.d)[0];
 parla(ph==='part'?D.part+'. '+D.regola:ph==='read'?D.t==='normale'?D.q:'Domanda pazza! '+D.name+'. '+D.rule:ph==='open'&&D.t!=='normale'?D.q:ph==='reveal'?'La risposta giusta è: '+D.a[D.r]:ph==='punti'?v?'Più veloce di tutti: '+v.name:'Nessuno ha indovinato!':ph==='rank'&&A[0]?'In testa: '+A[0].name+', con '+A[0].pts+' punti':ph==='finem'?D.esito:ph==='end'&&A[0]?'Vince la serata: '+A[0].name+'! Complimenti!':'',{part:900,reveal:700,end:5200}[ph]||150)}
// ---- impostazioni ----
function chk(id,t,v){const i=el('input');i.type='checkbox';i.id=id;i.checked=v;return el('label','k',i,t)}
let catK='';function form(){const c=D.cfg;for(const k of['n','ns','nf','q','secs','every','source','wait','ssid','wifi'])if(document.activeElement!==$('c_'+k))$('c_'+k).value=c[k];$('c_phone').checked=c.phone;$('c_eq').checked=c.eq;$('c_auto').checked=c.auto;$('c_voice').checked=c.voice;
 if(!$('c_types').children.length)for(const t in D.types)if(t!=='normale')$('c_types').append(chk('t_'+t,D.types[t],c.types[t]));for(const t in D.types)if(t!=='normale')$('t_'+t).checked=!!c.types[t];
 const k=JSON.stringify(D.cats);if(k!==catK){catK=k;$('c_cats').replaceChildren(...D.cats.map((x,i)=>{const l=chk('k_'+i,x.name+' ('+x.new+')',true);l.firstChild.dataset.c=x.name;return l}))}$('c_cats').querySelectorAll('input').forEach(i=>{i.checked=!c.off.includes(i.dataset.c)})}
$('cf').onsubmit=e=>e.preventDefault();$('cf').onchange=()=>{const c={types:{},off:[...$('c_cats').querySelectorAll('input')].filter(i=>!i.checked).map(i=>i.dataset.c)};for(const k of['n','ns','nf','q','secs','every','source','wait','ssid','wifi'])c[k]=$('c_'+k).value;for(const t in D.types)if(t!=='normale')c.types[t]=$('t_'+t).checked;c.phone=$('c_phone').checked;c.eq=$('c_eq').checked;c.auto=$('c_auto').checked;c.voice=$('c_voice').checked;op('cfg',{c})};
// ---- scaletta e domande proprie ----
async function linea(){if(!$('dl').open)return;const r=await op('line');if(!r)return;const first=r.phase==='lobby'?0:r.idx+1;$('ln').replaceChildren(...r.line.map((e,i)=>{const fatta=i<first,s=el('select');s.setAttribute('aria-label','Tipo');for(const t in D.types){const o=el('option','',D.types[t]);o.value=t;s.append(o)}s.value=e.t;const go=(o,b)=>async()=>{await op(o,{i,...b});linea()};s.onchange=async()=>{await op('type',{i,t:s.value});linea()};const b=(t,a,f)=>{const x=el('button','',t);x.setAttribute('aria-label',a);x.title=a;x.onclick=f;return x};
 const up=b('↑','Sposta su',go('up'));up.disabled=i<=first;return el('li',fatta?'fatta':'',el('p','',el('b','',(i+1)+'. '+['Prova','Qualificazione','Spareggio','Finale'][e.m]+', '+e.cat+' – '),e.q+' ',el('b','','→ '+e.a[e.r])),fatta?'':el('div','r',s,up,b('Cambia','Cambia domanda',go('swap')),b('×','Togli',go('cut'))))}));if(!r.line.length)$('ln').append(el('li','','Ancora vuota: se parti così, la preparo da sola.'))}
$('dl').ontoggle=linea;$('bu').onclick=async()=>{await op('build');linea()};
let ft=0;$('fw').oninput=()=>{clearTimeout(ft);ft=setTimeout(cerca,250)};async function cerca(){const w=$('fw').value.trim();if(!w)return $('fr').replaceChildren();const r=await op('find',{w});if(!r)return;$('fr').replaceChildren(...r.r.map(q=>{const b=el('button','','Aggiungi');b.onclick=async()=>{await op('put',{q:q.id});linea();cerca()};return el('li','',el('p','',q.cat+' – '+q.q+(q.old?' (già uscita)':'')),b)}));if(!r.n)$('fr').append(el('li','','Nessuna domanda trovata.'))}
async function mie(){if(!$('dm').open)return;const r=await op('mine');if(r)$('mn').replaceChildren(...r.mine.slice().reverse().map(q=>{const b=el('button');twice(b,'Elimina',async()=>{await op('del',{q:q.id});mie()});return el('li','',el('p','',el('b','',q.cat+' – '),q.q+' ',el('b','','→ '+('n'in q?anno(q.n,q.u):q.a[0]))),b)}))}
$('dm').ontoggle=mie;$('qa').onsubmit=async e=>{e.preventDefault();const t=$('qt').value;if(!t.trim())return;const r=await op('load',{text:t});if(!r)return;$('qm').textContent=(r.ok===1?'Salvata 1 domanda.':'Salvate '+r.ok+' domande.')+(r.nbad?' Da correggere: '+r.bad.join(' '):'');if(!r.nbad)$('qt').value='';mie()};
// ---- squadre in regia ----
function squadre(){$('tsum').textContent='Squadre ('+D.teams.length+')';$('msum').textContent='Le mie domande ('+D.mine+')';$('tl').replaceChildren(...D.teams.map(t=>{const b=(x,a,f)=>{const n=el('button','',x);n.setAttribute('aria-label',a+' '+t.name);n.onclick=f;return n},x=b('×','Togli',()=>{if(x.dataset.s)return op('kick',{id:t.id});x.dataset.s=1;x.textContent='Togli?'});return el('li','',el('div','r'+(t.on?'':' x'),el('b','',t.pos+'. '+t.name+(t.on?'':' (non collegata)')),el('span','',num(t.pts)),b('−10','Togli 10 punti a',()=>op('pts',{id:t.id,d:-10})),b('+10','Dai 10 punti a',()=>op('pts',{id:t.id,d:10})),b('QR','Mostra il QR di',()=>{$('qn').textContent=t.name;qr($('qp').querySelector('.b'),(D.url||location.origin)+'/#s='+t.id);$('qp').hidden=false}),x))}))}
// ---- schermo grande ----
const BT={lobby:'Inizia la serata',part:'Prima domanda',read:'Via al tempo',flash:'Fai sparire l’immagine',open:'Chiudi le risposte',closed:'Risposta giusta',reveal:'Punti della domanda',punti:'Avanti',rank:'Prossima domanda',finem:'Prossima partita',end:'Serata finita'};
const nomi=(a,f,n=40)=>{const c=el('div','chips',...a.slice(0,n).map(f));if(a.length>n)c.append(el('span','','+'+(a.length-n)));return c};
function dom(sola){return el('p','dom'+(D.q.length>95?' lunga':'')+(sola?' sola':''),D.q)}
function scena(){const T=D.teams,S=$('stage'),put=(...x)=>S.replaceChildren(...x.filter(Boolean)),h=(t,c)=>el('h1',c||'',t),p=t=>el('p','',t),ph=D.phase;
 if(ph==='lobby'){const w=D.cfg.ssid,e=s=>s.replace(/([\\;,:"])/g,'\\$1'),Q=(t,c,s)=>{const b=el('div','b');qr(b,c);return el('div','qb',el('h2','',t),b,el('p','',s))},qs=el('div','qrs'+(w?' due':''));if(w)qs.append(Q('1. Entrate nel Wi‑Fi','WIFI:T:'+(D.cfg.wifi?'WPA':'nopass')+';S:'+e(w)+';'+(D.cfg.wifi?'P:'+e(D.cfg.wifi)+';':'')+';','Rete: '+w));if(D.url)qs.append(Q(w?'2. Iscrivete la squadra':'Iscrivete la squadra',D.url,D.url.replace(/^https?:\/\//,'')));else qs.append(p('Collega il Mac al Wi‑Fi del bar: il codice appare qui.'));
  return put(el('div','lob',el('div','',brand('big1'),p('Inquadrate il codice con la fotocamera, scegliete un nome e il telefono diventa la vostra pulsantiera.'),(()=>{const c=el('p','cat');c.id='cd';return c})(),T.length?nomi(T,t=>el('span','on'+(t.on?'':' off'),t.name),30):''),qs))}
 const A=T.filter(t=>t.att),paz=D.t&&D.t!=='normale',img=c=>{const b=el('div','img '+(c||''));b.innerHTML=D.img;return b};
 const lista=(a,f,due)=>{const r=el('div','rk'+(due?' due':''),...a.map(f));r.style.setProperty('--r',Math.ceil(a.length/2));return r};
 const gen=(a,f)=>{const mx=Math.max(1,...a.map(t=>t.pts));return lista(a,t=>{const d=el('div',(t.pos===1&&t.pts>0?'uno ':'')+(f&&f(t)?'taglio':''),el('span','',t.pos+'º'),el('span','n',t.name),el('span','',num(t.pts)));d.style.setProperty('--w',Math.max(0,t.pts)/mx*100+'%');return d},a.length>8)};
 if(ph==='part')return put(el('div','cen',el('span','cat',A.length+' squadre in gara, '+D.tot+(D.tot===1?' domanda':' domande')),h(D.part),p(D.regola)));
 if(ph==='read')return put(paz?el('div','cen',el('span','cat','Domanda pazza, fino a '+num(D.max)+' punti'),h(D.name),p(D.rule)):dom(1));
 if(ph==='flash')return put(img('sola'));
 if(ph==='open'||ph==='closed'){const ch=nomi(A.filter(t=>t.on||t.in),t=>el('span',t.in?'on':'',t.name));return put(dom(),D.img?el('div','duo',img(),opz()):opz(),D.img?'':ch)}
 if(ph==='reveal')return put(dom(),D.img?el('div','duo',img(),opz(1)):opz(1));
 if(ph==='punti'){const a=A.filter(t=>t.res).sort((x,y)=>y.res.d-x.res.d).slice(0,18);return put(el('span','cat','Punti di questa domanda'),a.length?lista(a,t=>el('div','',el('span','',t.res.pos+'º'),el('span','n',t.name),el('span','t',tempo(t.res.s)),el('span',t.res.d<0?'meno':'q',sgn(t.res.d))),a.length>8):el('div','cen',p('Nessuno ha risposto.')))}
 if(ph==='rank')return put(el('span','cat','Classifica generale, '+D.part.toLowerCase()+', '+(D.idx+1)+' di '+D.tot),gen(A.slice(0,10)));
 if(ph==='finem')return put(el('span','cat',D.esito),gen(A.slice(0,18),t=>t.fin));
 if(ph==='end'){const a=A.slice(0,3);return put(el('div','pod',...a.map((t,i)=>el('div','p'+(i+1),el('i','',t.pos+'º'),el('b','',t.name),el('span','',num(t.pts)+' punti')))),A.length>3?nomi(A.slice(3),t=>el('span','',t.pos+'º '+t.name+' '+num(t.pts)),24):'')}}
// tante squadre: toglie le ultime etichette finche' non ci stanno e scrive quante mancano
function pota(){document.querySelectorAll('#stage .chips').forEach(c=>{let n=0,p=null;while(c.scrollHeight>c.clientHeight+2&&c.children.length>1){if(p)p.remove();const l=c.lastChild;n+=/^\+\d+$/.test(l.textContent)?+l.textContent:1;l.remove();p=el('span','','+'+n);c.append(p)}})}
addEventListener('resize',()=>{if(D&&!TEL&&D.phase!=='end'){scena();pota()}});
function opz(r){const n=D.a.map((_,i)=>D.teams.filter(t=>t.v===i).length);return el('div','opts'+(D.a.length>4||D.img?' cinque':''),...D.a.map((t,i)=>el('div','o o'+i+(r?i===D.r?' win':' dim':''),el('i','',L[i]),t,r?el('b','',String(n[i])):'')))}
function draw(){const ph=D.phase,b=BT[ph],finita=ph==='end',A=D.teams.filter(t=>t.att);$('ic').textContent=ph==='open'?A.filter(t=>t.in).length+' risposte su '+A.filter(t=>t.on).length:D.t==='normale'&&['read','closed','reveal'].includes(ph)?D.cat+', max '+num(D.max):'';$('iq').textContent=D.idx>=0&&!finita&&ph!=='part'?D.part+' '+(D.idx+1)+' di '+D.tot:'';
 for(const i of['nx','nx2']){$(i).textContent=b+(i==='nx'&&!finita?' (spazio)':'');$(i).disabled=finita}for(const i of['pz','pz2']){$(i).textContent=D.pause?'Riprendi (P)':'Pausa (P)';$(i).hidden=!D.cfg.auto||finita||ph==='lobby'}$('vo').disabled=!['read','flash','open','closed','reveal','punti'].includes(ph);$('fi').disabled=!['part','read','punti','rank'].includes(ph);$('bu').disabled=ph!=='lobby';
 $('sl').replaceChildren(...[el('b','',ph==='lobby'?D.teams.length+' squadre iscritte':finita?'Serata finita':D.part+(D.idx>=0?', '+(D.idx+1)+' di '+D.tot+' – '+D.name+' – '+D.cat:'')),D.q?el('p','',D.q):'',D.key&&!finita?el('p','k',D.key):'',ph==='open'?el('p','',A.filter(t=>t.in).length+' risposte su '+A.filter(t=>t.on).length):''].filter(Boolean));
 squadre();form();if(!TEL){const fermo=['rank','end','reveal','punti','finem'].includes(ph),sk=JSON.stringify([D.step,D.url,D.cfg.ssid,D.cfg.wifi,D.teams.map(t=>fermo?[t.id,t.name,t.pts]:t)]);if(sk!==scenaK){scenaK=sk;scena();pota()}
  if(prima&&prima.step!==D.step){if(prima.phase!==ph&&SU[ph])SU[ph]();racconta()}}
 const lk=D.part+D.idx+ph[0];if(lk!==lineK){lineK=lk;linea()}prima=D}
let tc=0;function tick(){const o=D&&(D.phase==='open'||D.phase==='flash'),s=o?fine?Math.max(0,(fine-performance.now())/1000):D.left:0;$('tbi').style.transform='scaleX('+(o?Math.min(1,s/D.secs):0)+')';$('clk').style.visibility=o?'visible':'hidden';if(o){const n=Math.ceil(s);$('clk').textContent=n;$('clk').className='f'+(n<=5?' fine':'');if(n!==tc){tc=n;if(n<=5&&n>0&&fine&&!TEL)SU.tic()}}if(D&&!TEL){const r=finoA?Math.max(0,Math.ceil((finoA-performance.now())/1000)):0,mm=Math.floor(r/60)+':'+String(r%60).padStart(2,'0'),h=avviso||(D.pause?'In pausa':finoA?D.phase==='lobby'?'Si comincia tra '+mm:D.phase==='end'?'Nuova serata tra '+mm:'Avanti da sola tra '+r:!AC&&D.phase==='lobby'?'Fai un clic qui per accendere voce e suoni':'');if($('hint').textContent!==h)$('hint').textContent=h;const cd=$('cd');if(cd)cd.textContent=finoA?'Si comincia tra '+mm:''}requestAnimationFrame(tick)}
// ---- collegamento ----
let es,heard=0,lost=0,bk=0;const bget=()=>{try{const b=JSON.parse(localStorage.getItem('quizzone-backup'));return b?b.s:null}catch(e){return null}};
function backup(){if(!WEB||bk)return;bk=setTimeout(()=>{bk=0;fetch('/backup?k='+K).then(r=>r.ok?r.json():null).then(s=>{if(s)localStorage.setItem('quizzone-backup',JSON.stringify({t:Date.now(),s}))}).catch(()=>{})},800)}
function connect(){lost=0;if(es)es.close();heard=Date.now();es=new EventSource('/host-events?k='+encodeURIComponent(K));
 es.onmessage=e=>{heard=Date.now();const d=JSON.parse(e.data);if(d.fresh){if(TEL&&!bget()){$('off').textContent='Apri lo schermo grande sul Mac: riporta lui la partita.';$('off').hidden=false;return}post('/api/host',{k:K,op:'restore',s:bget()}).catch(()=>{});return}$('off').hidden=true;fine=d.phase==='open'||d.phase==='flash'?performance.now()+d.left*1000:0;finoA=d.wait?performance.now()+d.wait*1000:0;D=d;const k=JSON.stringify({...d,left:0,wait:0});if(k!==shown){shown=k;draw();backup()}};es.onerror=again}
function again(){if(lost||chiuso)return;es.close();lost=setTimeout(async function re(){$('off').textContent='Collegamento perso, riprovo…';$('off').hidden=false;try{const r=await(await fetch('/ping?k='+encodeURIComponent(K))).json();r.ok?connect():location.reload()}catch(e){lost=setTimeout(re,2000)}},1200)}
setInterval(()=>{if(!lost&&Date.now()-heard>28000)again()},4000);if(WEB)setInterval(()=>fetch('/ping').catch(()=>{}),240000);
connect();tick();
</script></body></html>'''

if __name__ == "__main__":
    main()
