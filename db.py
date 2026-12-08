import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
conn = sqlite3.connect(os.path.join(BASE_DIR, "Lib.db"))
c=conn.cursor()

c.execute('''create table if not exists user(
          id integer primary key autoincrement,
          username text not null unique,
          pw text not null,
          salt text not null)''')

c.execute('''create table if not exists books(
          id integer primary key autoincrement,
          userid integer not null,
          bookname text not null,
          author text not null,
          type text not null,
          status text not null default 'not read' check(status in ('not read', 'reading', 'read')),
          rating integer not null default 0 check(rating >= 0 and rating <= 10),
          tPage integer not null check(tPage > 0),
          rPage integer not null default 0 check(rPage >= 0 and rPage <= tPage),
          pdfF text not null default 'not uploaded',
          imageF text not null default 'not uploaded',
          foreign key (userid) references user(id) on delete cascade)''')

c.execute('''create table if not exists comments(
          id integer primary key autoincrement,
          bookid integer not null,
          userid integer not null,
          comment text not null,
          date timestamp default current_timestamp not null,
          foreign key (bookid) references books(id) on delete cascade,
          foreign key (userid) references user(id) on delete cascade)''')

conn.commit()
conn.close()