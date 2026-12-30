// Before Rust 2021, a closure captures whole variables. That decides when their parts are dropped.
// After a program of TwinRattle (Apache-2.0).
struct Loud(u8);

impl Drop for Loud {
    fn drop(&mut self) {
        print!("drop{} ", self.0);
    }
}

struct Pair {
    first: Loud,
    second: Loud,
    count: u8,
}

fn main() {
    {
        let pair = (Loud(1), Loud(2));
        let closure = move || {
            let _it = &pair.0;
        };
        closure();
        drop(closure);
        print!("; ");
    }
    println!(".");
    {
        let pair = Pair { first: Loud(3), second: Loud(4), count: 7 };
        let closure = move || pair.count;
        print!("{} ", closure());
        drop(closure);
        print!("; ");
    }
    println!(".");
    {
        let mut pair = Pair { first: Loud(5), second: Loud(6), count: 0 };
        let mut closure = || pair.count += 1;
        closure();
        closure();
        print!("{} ", pair.count);
        let reference = &pair;
        let closure = || reference.first.0 + reference.second.0;
        print!("{} ", closure());
        // Writing through a `&mut` doesn't ask `mut` of the variable that holds it.
        let mut total = 0;
        let holder = (&mut total,);
        let mut add = || *holder.0 += 1;
        add();
        print!("{total} ");
    }
    println!(".");
}
